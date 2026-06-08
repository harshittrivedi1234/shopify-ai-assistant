# 🛍 ShopBot – AI Shopify Chatbot (v2)

## ⚡ Quick Start

```bash
# 1. Extract zip and enter folder
cd shopify-chatbot

# 2. Create virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Mac/Linux

# 3. Install dependencies
pip install -r requirements.txt

# 4. Setup .env
copy .env.example .env         # Windows
# cp .env.example .env         # Mac/Linux
# → Fill in your keys (see below)

# 5. Run
python main.py

# 6. Open browser
# http://localhost:8000
```

---

## 🔑 Keys You Need

### Groq API Key (FREE)
1. Go to https://console.groq.com
2. Sign up → API Keys → Create API Key
3. Paste into `.env` as `GROQ_API_KEY=gsk_...`

### Shopify Admin API Token
1. Shopify Admin → **Settings → Apps and sales channels**
2. Click **Develop apps** → **Create an app** → give it a name
3. Click **Configure Admin API scopes** → enable:
   - ✅ `read_customers`
   - ✅ `read_orders`
   - ✅ `write_orders`
   - ✅ `read_products`
4. Click **Save** → then **Install app**
5. Copy the **Admin API access token** (starts with `shpat_`)
6. Paste into `.env` as `SHOPIFY_ADMIN_API_TOKEN=shpat_...`

---

## ✅ Check if Keys Are Working

After starting the server, open this URL in browser:
```
http://localhost:8000/health
```
You should see:
```json
{
  "status": "ok",
  "shopify": "configured",
  "groq": "configured"
}
```
If you see `ERROR:` next to shopify or groq → fix that key first!

---

## 🐛 Common Errors & Fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `Login failed` | Wrong Shopify URL or token | Check `/health` endpoint |
| `401 Unauthorized` | Bad API token | Re-copy token from Shopify |
| `404 Not Found` | Wrong store URL | Use `https://yourstore.myshopify.com` |
| `Cannot connect` | Wrong store URL format | Remove trailing slash from URL |
| `AuthenticationError` | Bad Groq key | Re-copy from console.groq.com |
| Email not found | Customer doesn't exist in Shopify | Check customer exists in Shopify Admin |
| `ModuleNotFoundError` | Wrong folder | Run `python main.py` from inside `shopify-chatbot/` folder |

---

## 📁 Project Structure

```
shopify-chatbot/
├── main.py                  ← Run this
├── requirements.txt
├── .env.example             ← Copy to .env
├── backend/
│   ├── agent.py             ← LangGraph AI brain
│   └── shopify_service.py   ← Shopify API
├── frontend/static/
│   ├── css/style.css
│   └── js/chat.js
└── templates/
    └── index.html
```
