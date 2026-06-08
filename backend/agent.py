
"""
agent.py – v14 FINAL: Price filter + Quantity + RAG
"""
from __future__ import annotations
import os, json, re
import redis
from typing import Optional, TypedDict, Annotated
from dotenv import load_dotenv

from langchain_groq import ChatGroq
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages

from backend.shopify_service import (
    get_customer_by_email, get_orders_for_customer,
    get_products, get_variant_id, create_order,
)
from backend.rag_service import index_products, search_rag

load_dotenv()

def _llm():
    key = os.getenv("GROQ_API_KEY", "")
    if not key or "xxxx" in key:
        raise ValueError("GROQ_API_KEY not set")
    return ChatGroq(api_key=key, model="llama-3.1-8b-instant", temperature=0)

class ChatState(TypedDict):
    messages: Annotated[list, add_messages]
    email: Optional[str]
    customer: Optional[dict]
    orders: Optional[list]
    products: Optional[list]
    stage: str
    pending_product_id: Optional[int]
    pending_quantity: int
    last_bot_message: str
    error: Optional[str]

def _make_state(email="") -> ChatState:
    return ChatState(
        messages=[], email=email, customer=None, orders=None, products=None,
        stage="init", pending_product_id=None, pending_quantity=1,
        last_bot_message="", error=None,
    )

def _fmt_orders(orders):
    if not orders:
        return "No orders found."
    lines = []
    for o in orders:
        items = ", ".join(f"{li['title']} x{li['quantity']}" for li in o.get("line_items", []))
        status = o.get("fulfillment_status") or "unfulfilled"
        lines.append(f"Order #{o['order_number']} | {o.get('created_at','')[:10]} | {status} | ₹{o.get('current_total_price','?')} | {items}")
    return "\n".join(lines)

def _fmt_products(products):
    if not products:
        return "No products available."
    return "\n".join(
        f"{i}. {p['title']} – ₹{p.get('variants',[{}])[0].get('price','?')}"
        for i, p in enumerate(products, 1)
    )

def _products_ctx(products):
    if not products:
        return "No products"
    lines = []
    for i, p in enumerate(products, 1):
        v = p.get("variants", [{}])[0]
        lines.append(f"{i}. {p['title']} (id:{p['id']}) | price:₹{v.get('price','?')} | stock:{v.get('inventory_quantity',0)}")
    return "\n".join(lines)

def _find_product(text: str, products: list) -> Optional[dict]:
    text = text.strip().lower()
    if text.isdigit():
        idx = int(text) - 1
        if 0 <= idx < len(products):
            return products[idx]
    for p in products:
        if p["title"].lower() == text:
            return p
    for p in products:
        title = p["title"].lower()
        if title in text or text in title:
            return p
    for p in products:
        for word in p["title"].lower().split():
            if word == text or word in text or text in word:
                return p
    return None

def _filter_by_price(products: list, max_price=None, min_price=None) -> list:
    filtered = []
    for p in products:
        try:
            price = float(p.get("variants",[{}])[0].get("price", 0))
            if max_price and price > max_price:
                continue
            if min_price and price < min_price:
                continue
            filtered.append(p)
        except:
            filtered.append(p)
    return filtered

def _extract_price_filter(text: str):
    text = text.lower()
    max_price = min_price = None
    under = re.search(r'(?:under|below|less than|upto|up to|se kam|within|max)\s*₹?\s*(\d+)', text)
    if under:
        max_price = float(under.group(1))
    above = re.search(r'(?:above|over|more than|greater than|se upar|se zyada|min)\s*₹?\s*(\d+)', text)
    if above:
        min_price = float(above.group(1))
    between = re.search(r'between\s*₹?\s*(\d+)\s*(?:and|to|-)\s*₹?\s*(\d+)', text)
    if between:
        min_price = float(between.group(1))
        max_price = float(between.group(2))
    return min_price, max_price

def _filter_by_name_and_price(products, query, max_price=None, min_price=None):
    query = query.lower()

    matched_products = []

    for p in products:
        title = p["title"].lower()

        try:
            price = float(p.get("variants",[{}])[0].get("price",0))
        except:
            price = 0

        if title not in query:
            continue

        if max_price is not None and price > max_price:
            continue

        if min_price is not None and price < min_price:
            continue

        matched_products.append(p)

    return matched_products

async def _get_customer(email):
    import httpx
    S = os.getenv("SHOPIFY_STORE_URL","").rstrip("/")
    T = os.getenv("SHOPIFY_ADMIN_API_TOKEN","")
    V = os.getenv("SHOPIFY_API_VERSION","2026-04")
    H = {"X-Shopify-Access-Token": T, "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{S}/admin/api/{V}/customers/search.json",
                        headers=H, params={"query": f"email:{email}", "limit": 5})
        if r.status_code == 401:
            raise ValueError("401 Unauthorized")
        r.raise_for_status()
        customers = r.json().get("customers", [])
        if not customers:
            return None
        for cu in customers:
            if (cu.get("email") or "").strip().lower() == email.strip().lower():
                return cu
        r2 = await c.get(f"{S}/admin/api/{V}/customers/{customers[0]['id']}.json", headers=H)
        r2.raise_for_status()
        cu = r2.json().get("customer", {})
        if not cu.get("email"):
            cu["email"] = email
        return cu

# ── Lookup ────────────────────────────────────────────────────────────────
async def node_lookup(state: ChatState) -> dict:
    email = state["email"]
    try:
        customer = await _get_customer(email)
    except Exception as e:
        msg = f"⚠️ Error: {e}"
        return {"stage": "error", "last_bot_message": msg, "messages": [AIMessage(content=msg)]}

    if not customer:
        msg = f"❌ No account found for **{email}**. Please register on our store first."
        return {"stage": "no_account", "last_bot_message": msg, "messages": [AIMessage(content=msg)]}

    try:
        orders = await get_orders_for_customer(customer["id"])
    except:
        orders = []
    try:
        products = await get_products(10)
        # Index products into RAG
        try:
            index_products(products)
        except:
            pass
    except:
        products = []

    name = f"{customer.get('first_name','')} {customer.get('last_name','')}".strip() or email
    orders_text = _fmt_orders(orders)

    if orders:
        greeting = (f"👋 Welcome back, **{name}**!\n\n"
                    f"📦 Your orders:\n{orders_text}\n\n"
                    f"Would you like to browse products or place a new order?")
    else:
        greeting = (f"👋 Welcome, **{name}**!\n\n"
                    f"You have no orders yet. Would you like to browse our products?")

    return {"customer": customer, "orders": orders, "products": products,
            "stage": "orders", "last_bot_message": greeting,
            "messages": [AIMessage(content=greeting)]}
async def rewrite_search_query(query: str) -> str:
    try:
        r = await _llm().ainvoke([
            SystemMessage(
                content="""
Rewrite the customer's search query into a clear ecommerce support query.

Examples:
money back time -> refund processing time
return period -> return policy duration
where is my parcel -> order tracking status
cancel purchase -> order cancellation policy

Return ONLY the rewritten query.
"""
            ),
            HumanMessage(content=query)
        ])

        return r.content.strip()

    except:
        return query



# ── Chat ──────────────────────────────────────────────────────────────────
async def node_chat(state: ChatState) -> dict:
    user_msg = state["messages"][-1].content if state["messages"] else ""
    stage    = state["stage"]
    products = state.get("products") or []
    customer = state.get("customer") or {}
    orders   = state.get("orders") or []

    orders_text      = _fmt_orders(orders)
    products_display = _fmt_products(products)
    products_ctx     = _products_ctx(products)

    pending = next((p for p in products if p["id"] == state.get("pending_product_id")), None)
    pending_info = f"{pending['title']} ₹{pending.get('variants',[{}])[0].get('price','?')}" if pending else "None"

    u = user_msg.lower().strip()

    
    
    min_price, max_price = _extract_price_filter(user_msg)
    has_price_filter = min_price is not None or max_price is not None
    print("PRICE FILTER CHECK:", user_msg)
    print("MIN =", min_price, "MAX =", max_price)

    rag_keywords = [
        "refund",
        "return",
        "shipping",
        "delivery",
        "policy",
        "warranty",
        "payment",
        "track",
        "tracking",
        "money back",
        "business days"
    ]

    is_rag_query = any(
        keyword in u
        for keyword in rag_keywords
    )

    # ── STAGE: asking_quantity ────────────────────────────────────────────
    if stage == "asking_quantity":
        u = user_msg.lower().strip()

        if u in ["no", "nahi", "nhi", "cancel", "nope"]:

            msg = "Order cancelled."

            return {
                "stage": "recommend",
                "pending_product_id": None,
                "pending_quantity": 1,
                "last_bot_message": msg,
                "messages": [AIMessage(content=msg)]
            }

        qty_match = re.search(r'\b(\d+)\b', user_msg)

        if qty_match:

            qty = max(1, min(100, int(qty_match.group(1))))

            pid = state.get("pending_product_id")

            p = next((x for x in products if x["id"] == pid), None)

            if p:

                price = p.get("variants",[{}])[0].get("price","?")

                try:
                    total_str = f"₹{float(price)*qty:.2f}"
                except:
                    total_str = f"₹{price} x{qty}"

                msg = (
                    f"**{p['title']}** x{qty} – Total: {total_str}\n\n"
                    f"Confirm order? Reply **yes** or **no**."
                )

                return {
                    "stage":"ordering",
                    "pending_product_id":pid,
                    "pending_quantity":qty,
                    "last_bot_message":msg,
                    "messages":[AIMessage(content=msg)]
                }

        

        bypass_words = [
            "refund",
            "return",
            "policy",
            "shipping",
            "delivery",
            "payment",
            "tracking",
            "track",
            "money back",
            "browse",
            "product",
            "pendrive",
            "ac"
        ]

        if any(word in u for word in bypass_words):

            pass

        else:

            pass
    
    # ── STAGE: ordering ───────────────────────────────────────────────────
    if stage == "ordering":
        YES = ["yes","haan","ha","ok","sure","confirm","place","kar do",
               "order karo","yep","yeah","proceed","bilkul","ho jaye","karo","chalega"]
        NO  = ["no","nahi","na","cancel","nope","mat","nhi","don't","dont","ruko"]

        is_yes = any(w in u for w in YES)
        is_no  = any(w in u for w in NO)

        if is_yes and not is_no:
            pid = state.get("pending_product_id")
            qty = state.get("pending_quantity", 1)
            vid = get_variant_id(products, pid) if pid else None
            if vid and customer:
                try:
                    order   = await create_order(customer, vid, qty)
                    order_n = order.get("order_number","N/A")
                    total   = order.get("current_total_price","?")
                    msg = f"✅ Order **#{order_n}** placed! Quantity: {qty} | Total: ₹{total}"
                    return {"stage":"orders","pending_product_id":None,"pending_quantity":1,
                            "last_bot_message":msg,"messages":[AIMessage(content=msg)]}
                except Exception as e:
                    msg = f"❌ Order failed: {e}"
                    return {"stage":"orders","last_bot_message":msg,"messages":[AIMessage(content=msg)]}
            msg = f"Which product would you like?\n\n{products_display}"
            return {"stage":"recommend","last_bot_message":msg,"messages":[AIMessage(content=msg)]}

        elif is_no:
            msg = f"Order cancelled."
            return {"stage":"recommend","pending_product_id":None,"pending_quantity":1,
                    "last_bot_message":msg,"messages":[AIMessage(content=msg)]}
        else: 
            qty = state.get("pending_quantity",1)
            msg = f"Confirm order for **{pending_info}** x{qty}?\n\nReply **yes** or **no**."
            return {"last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    # ── STAGE: recommend — direct product match ───────────────────────────
    if stage == "recommend":
        info_words = ["price","stock","quantity","kitna","cost","details","info","kaisa","kya hai","how much","return","warranty","shipping"]
        is_info = any(k in u for k in info_words)

        # if not is_info:
        if not is_info and not has_price_filter:
            matched = _find_product(u, products)
            if matched:
                msg = f"How many **{matched['title']}** would you like to order?"
                return {"stage":"asking_quantity","pending_product_id":matched["id"],"pending_quantity":1,
                        "last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    

    if max_price or min_price:

        product_match = None

        for p in products:
            if p["title"].lower() in user_msg.lower():
                product_match = p["title"]
                break

        if product_match:
            filtered = _filter_by_name_and_price(
                products,
                user_msg,
                max_price,
                min_price
            )
        else:
            filtered = _filter_by_price(
                products,
                max_price,
                min_price
            )
        if filtered:
            
            if len(filtered) == 1:
                p = filtered[0]

                try:
                    price = p.get("variants", [{}])[0].get("price", "?")
                except:
                    price = "?"

                msg = (
                    f"I found 1 product: {p['title']} (₹{price}). "
                    f"Type 'order' to buy it or ask for more details."
                )

                return {
                    "stage": "recommend",
                    "pending_product_id": p["id"],
                    "last_bot_message": msg,
                    "messages": [AIMessage(content=msg)]
                }


            
            filtered_display = _fmt_products(filtered)
            if max_price and min_price:
                label = f"between ₹{min_price} and ₹{max_price}"
            elif max_price:
                label = f"under ₹{max_price}"
            else:
                label = f"above ₹{min_price}"
            msg = f"🛍 Products {label}:\n\n{filtered_display}\n\nType name or number to order."
        else:
            label = f"under ₹{max_price}" if max_price else f"above ₹{min_price}"
            msg = f"No products available {label}."
        return {"stage":"recommend","last_bot_message":msg,"messages":[AIMessage(content=msg)]}
    
    

   
    if is_rag_query:

        rewritten_query = await rewrite_search_query(user_msg)

        rag_context = search_rag(rewritten_query)

        if rag_context:
            try:
                rag_prompt = (f"Answer this question using the information below. "
                              f"Be direct and short (max 2-3 lines).\n\n"
                              f"Information:\n{rag_context}\n\n"
                              f"Question: {user_msg}")
                r = await _llm().ainvoke([
                   
                    SystemMessage(
                        content="""
                    You are ShopBot.

                    Use only the provided context.

                    Do not invent refund times,
                    shipping times,
                    prices,
                    warranty periods,
                    return periods,
                    or policy details.

                    If the answer is not present in the context,
                    say:
                    'I could not find that information.'

                    Keep answers under 3 lines.
                    """
                    ),
                    HumanMessage(content=rag_prompt)
                ])
            
                return {
                    "stage": "recommend",
                    "pending_product_id": None,
                    "pending_quantity": 1,
                    "last_bot_message": r.content.strip(),
                    "messages":[AIMessage(content=r.content.strip())]
                }
            except:
                pass

    # ── LLM intent detection ──────────────────────────────────────────────
    master_prompt = f"""You are ShopBot intent classifier.

Products:
{products_ctx}

Orders:
{orders_text}

Stage: {stage}
Pending: {pending_info}
User: "{user_msg}"

Return ONE JSON only:

{{"action": "show_products"}}
{{"action": "show_orders"}}
{{"action": "order_detail", "order_number": 1009}}
{{"action": "product_info", "product_id": <id>}}
{{"action": "select_product", "product_id": <id>}}
{{"action": "confirm_order"}}
{{"action": "cancel_order"}}
{{"action": "other", "reply": "short answer max 2 lines"}}

Rules:

- Product name ONLY = select_product
Examples:
"pendrive"
"ac"
"1"
"2"

- User asking information/details/features/specification/description/about a product = product_info
Examples:
"tell me about pendrive"
"details of pendrive"
"information about pendrive"
"describe ac"
"pendrive features"
"pendrive price"
"pendrive stock"

- Product number:
"1" = first product
"2" = second product

- quantity/price/stock/details/features/about = product_info

- buy/order/purchase/select product = select_product
Examples:
"buy pendrive"
"order pendrive"
"purchase ac"

- yes/haan/ok = confirm_order only if stage is ordering

- no/cancel = cancel_order

- Only JSON.
"""

    try:
        r = await _llm().ainvoke([HumanMessage(content=master_prompt)])
        raw = r.content.strip().replace("```json","").replace("```","").strip()
        json_match = re.search(r'\{.*\}', raw, re.DOTALL)
        data = json.loads(json_match.group()) if json_match else {"action":"other","reply":raw}
        action = data.get("action","other")
        print("USER =", user_msg)
        print("RAW LLM =", raw)
        print("ACTION =", action)
        print("DATA =", data)
    except:
        action = "other"
        data = {"reply": "Sorry, please try again."}

    if user_msg.lower().strip() == "order" and state.get("pending_product_id"):

        p = next(
            (x for x in products if x["id"] == state["pending_product_id"]),
            None
        )

        if p:
            msg = f"How many **{p['title']}** would you like to order?"

            return {
                "stage": "asking_quantity",
                "pending_product_id": p["id"],
                "pending_quantity": 1,
                "last_bot_message": msg,
                "messages": [AIMessage(content=msg)]
            }

    if action == "show_products":
        msg = f"🛍 Our products:\n\n{products_display}\n\nType name or number to order."
        # return {"stage":"recommend","last_bot_message":msg,"messages":[AIMessage(content=msg)]}
        return {
            "stage":"recommend",
            "pending_product_id": None,
            "pending_quantity": 1,
            "last_bot_message":msg,
            "messages":[AIMessage(content=msg)]
        }
    if action == "show_orders":
        msg = f"📦 Your orders:\n\n{orders_text}"
        return {"last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    if action == "order_detail":
        order_num = data.get("order_number")
        if not order_num:
            m = re.search(r'#?(\d{4,})', user_msg)
            if m: order_num = int(m.group(1))
        if order_num:
            found = next((o for o in orders if o.get("order_number") == int(order_num)), None)
            if found:
                items = ", ".join(f"{li['title']} x{li['quantity']}" for li in found.get("line_items",[]))
                msg = (f"📦 Order **#{found['order_number']}**\n"
                       f"Date: {found.get('created_at','')[:10]}\n"
                       f"Status: {found.get('fulfillment_status') or 'unfulfilled'}\n"
                       f"Total: ₹{found.get('current_total_price','?')}\n"
                       f"Items: {items}")
            else:
                msg = f"Order #{order_num} not found."
        else:
            msg = "Please provide order number."
        return {"last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    if action == "product_info":
        pid = data.get("product_id")
        p = next((x for x in products if x["id"] == pid), None)
        if not p:
            p = _find_product(user_msg, products)
        if p:
            v = p.get("variants",[{}])[0]
            # Also get RAG context for product description
            rag_ctx = search_rag(f"{p['title']} description features")
            extra = ""
            if rag_ctx and p["title"].lower() in rag_ctx.lower():
                lines = [l for l in rag_ctx.split('\n') if 'Description:' in l]
                if lines:
                    extra = "\n" + lines[0].replace("Description:","").strip()
            msg = (f"**{p['title']}**\n"
                   f"Price: ₹{v.get('price','?')}\n"
                   f"Stock: {v.get('inventory_quantity',0)} units{extra}")
        else:
            msg = "That product is not in our store."
        # return {"last_bot_message":msg,"messages":[AIMessage(content=msg)]}
        return {
            "stage": "recommend",
            "pending_product_id": None,
            "pending_quantity": 1,
            "last_bot_message": msg,
            "messages":[AIMessage(content=msg)]
        }
    print("ACTION =", action)
    print("USER =", user_msg)
    if action == "select_product":
        pid = data.get("product_id")
        p = next((x for x in products if x["id"] == pid), None)
        if not p:
            p = _find_product(user_msg, products)
        if p:
            msg = f"How many **{p['title']}** would you like to order?"
            return {"stage":"asking_quantity","pending_product_id":p["id"],"pending_quantity":1,
                    "last_bot_message":msg,"messages":[AIMessage(content=msg)]}
        msg = f"Product not found.\n\n{products_display}"
        return {"stage":"recommend","last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    if action == "confirm_order":
        pid = state.get("pending_product_id")
        vid = get_variant_id(products, pid) if pid else None
        if vid and customer:
            try:
                qty   = state.get("pending_quantity",1)
                order = await create_order(customer, vid, qty)
                order_n = order.get("order_number","N/A")
                total   = order.get("current_total_price","?")
                msg = f"✅ Order **#{order_n}** placed! Quantity: {qty} | Total: ₹{total}"
                return {"stage":"orders","pending_product_id":None,"pending_quantity":1,
                        "last_bot_message":msg,"messages":[AIMessage(content=msg)]}
            except Exception as e:
                msg = f"❌ Order failed: {e}"
                return {"stage":"orders","last_bot_message":msg,"messages":[AIMessage(content=msg)]}
        msg = f"Which product would you like?\n\n{products_display}"
        return {"stage":"recommend","last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    if action == "cancel_order":
        msg = f"Order cancelled.\n\n{products_display}"
        return {"stage":"recommend","pending_product_id":None,"pending_quantity":1,
                "last_bot_message":msg,"messages":[AIMessage(content=msg)]}

    # OTHER — try RAG first, then return LLM reply
    rag_ctx = search_rag(user_msg)
    if rag_ctx:
        try:
            rag_prompt = (f"Answer using only this info (max 2 lines):\n{rag_ctx}\n\nQuestion: {user_msg}")
            r = await _llm().ainvoke([
                SystemMessage(content="ShopBot. Max 2 lines. Only use provided info."),
                HumanMessage(content=rag_prompt)
            ])
            return {"last_bot_message":r.content.strip(),"messages":[AIMessage(content=r.content.strip())]}
        except:
            pass

    msg = data.get("reply","Sorry, please try again.")
    return {"last_bot_message":msg,"messages":[AIMessage(content=msg)]}

# ── Graph ─────────────────────────────────────────────────────────────────
def route_entry(state):
    return "lookup" if state.get("stage","init") == "init" else "chat"

def build_graph():
    g = StateGraph(ChatState)
    g.add_node("lookup", node_lookup)
    g.add_node("chat",   node_chat)
    g.set_conditional_entry_point(route_entry)
    g.add_conditional_edges("lookup", lambda s: END)
    g.add_conditional_edges("chat",   lambda s: END)
    return g.compile()

graph = build_graph()

def serialize_messages(messages):
    result = []

    for m in messages:
        if isinstance(m, HumanMessage):
            result.append({
                "type": "human",
                "content": m.content
            })
        elif isinstance(m, AIMessage):
            result.append({
                "type": "ai",
                "content": m.content
            })

    return result


def deserialize_messages(messages):
    result = []

    for m in messages:
        if m["type"] == "human":
            result.append(HumanMessage(content=m["content"]))
        else:
            result.append(AIMessage(content=m["content"]))

    return result

def serialize_state(state):
    return {
        "messages": serialize_messages(state.get("messages", [])),
        "email": state.get("email"),
        "customer": state.get("customer"),
        "orders": state.get("orders"),
        "products": state.get("products"),
        "stage": state.get("stage"),
        "pending_product_id": state.get("pending_product_id"),
        "pending_quantity": state.get("pending_quantity"),
        "last_bot_message": state.get("last_bot_message"),
        "error": state.get("error")
    }


def deserialize_state(data):
    data["messages"] = deserialize_messages(
        data.get("messages", [])
    )
    return data


redis_client = redis.Redis(
    host="localhost",
    port=6379,
    decode_responses=True
)



async def start_session(session_id, email):
    state  = _make_state(email=email)
    result = await graph.ainvoke(state)
    
    redis_client.set(
    f"session:{session_id}",
    json.dumps(serialize_state(result)),
    ex=86400
)
    return result["last_bot_message"]

async def chat_turn(session_id, user_message):
    raw = redis_client.get(f"session:{session_id}")

    if not raw:
        return "Session expired. Please refresh and enter your email again."

    state = deserialize_state(json.loads(raw))
    if not state:
        return "Session expired. Please refresh and enter your email again."
    updated = {**state, "messages": list(state["messages"]) + [HumanMessage(content=user_message)]}
    result  = await graph.ainvoke(updated)
    redis_client.set(
    f"session:{session_id}",
    json.dumps(serialize_state(result)),
    ex=86400
)
    return result["last_bot_message"]

def get_session_stage(session_id):
    raw = redis_client.get(f"session:{session_id}")

    if not raw:
        return "init"

    state = json.loads(raw)
    return state.get("stage", "init")
