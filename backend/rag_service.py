"""
rag_service.py - RAG using ChromaDB + Sentence Transformers
Stores product info, FAQs, policies for smart Q&A
"""
from __future__ import annotations
import os
from typing import Optional
import hashlib
from qdrant_client import QdrantClient
from rank_bm25 import BM25Okapi
from pypdf import PdfReader
from qdrant_client.models import Distance, VectorParams, PointStruct
from dotenv import load_dotenv

load_dotenv()

# Lazy imports to avoid startup errors
_qdrant_client = None
_collection_name = "shopbot_knowledge"
_embedder = None
_bm25 = None
_bm25_docs = []  

def _get_embedder():
    global _embedder
    if _embedder is None:
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer('all-MiniLM-L6-v2')
    return _embedder



def _get_qdrant():
    global _qdrant_client

    if _qdrant_client is None:

        _qdrant_client = QdrantClient(
            path="./qdrant_db"
        )

        collections = [
            c.name
            for c in _qdrant_client.get_collections().collections
        ]

        if _collection_name not in collections:

            _qdrant_client.create_collection(
                collection_name=_collection_name,
                vectors_config=VectorParams(
                    size=384,
                    distance=Distance.COSINE
                )
            )

    return _qdrant_client

def chunk_text(text, chunk_size=500, overlap=100):
    chunks = []

    start = 0

    while start < len(text):
        end = start + chunk_size

        chunks.append(
            text[start:end]
        )

        start += chunk_size - overlap

    return chunks

def load_knowledge_files():
    docs = []
    metas = []

    knowledge_dir = "knowledge"  
    print("KNOWLEDGE PATH =", os.path.abspath(knowledge_dir))
    print("FILES =", os.listdir(knowledge_dir) if os.path.exists(knowledge_dir) else "NOT FOUND")

    if not os.path.exists(knowledge_dir): 
        return docs, metas

    for filename in os.listdir(knowledge_dir):

        if not (
            filename.endswith(".txt")
            or filename.endswith(".pdf")
        ):
            continue

        filepath = os.path.join(knowledge_dir, filename)

        try:

            if filename.endswith(".txt"):

                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read().strip()

            elif filename.endswith(".pdf"):

                reader = PdfReader(filepath)

                pages = []

                for page in reader.pages:

                    text = page.extract_text()

                    if text:
                        pages.append(text)

                content = "\n".join(pages).strip()

            else:
                continue

            print("AFTER STRIP =", repr(content))

            if content:
                
                chunks = chunk_text(content)

                for idx, chunk in enumerate(chunks):

                    docs.append(chunk)

                    metas.append({
                        "type": "knowledge",
                        "source": filename,
                        "chunk": idx + 1
                    })

        except Exception as e:
            print(f"⚠️ Error reading {filename}: {e}")
    
    return docs, metas

def build_bm25_index(docs):
    global _bm25, _bm25_docs

    _bm25_docs = docs

    tokenized_docs = [
        doc.lower().split()
        for doc in docs
    ]

    _bm25 = BM25Okapi(tokenized_docs)

# ── Index products into RAG ───────────────────────────────────────────────
def index_products(products: list):
    """Index all Shopify products into ChromaDB."""
    if not products:
        return
    try:
        qdrant = _get_qdrant()
        embedder   = _get_embedder()

        docs, ids, metas = [], [], []
        for p in products:
            variants = p.get("variants", [{}])
            price    = variants[0].get("price", "?") if variants else "?"
            stock    = variants[0].get("inventory_quantity", 0) if variants else 0
            desc     = p.get("body_html", "") or p.get("description", "") or ""
            # Clean HTML
            import re
            desc = re.sub(r'<[^>]+>', '', desc).strip()

            text = (f"Product: {p['title']}\n"
                    f"Price: ₹{price}\n"
                    f"Stock: {stock} units\n"
                    f"Description: {desc if desc else 'No description available'}\n"
                    f"Tags: {p.get('tags','')}")

            docs.append(text)
            ids.append(f"product_{p['id']}")
            metas.append({
                "type": "product",
                "title": p["title"],
                "price": str(price),
                "stock": str(stock),
                "product_id": str(p["id"])
            })

        

        knowledge_docs, knowledge_metas = load_knowledge_files()

        for doc, meta in zip(knowledge_docs, knowledge_metas):
            docs.append(doc)
            metas.append(meta)

        # Generate embeddings
        build_bm25_index(docs)
        embeddings = embedder.encode(docs).tolist()

        
        points = []

        for doc, emb, meta in zip(docs, embeddings, metas):

            unique_key = f"{meta}_{doc}"

            point_id = hashlib.md5(
                unique_key.encode("utf-8")
            ).hexdigest()

            points.append(
                PointStruct(
                    id=point_id,
                    vector=emb,
                    payload={
                        "text": doc,
                        **meta
                    }
                )
            )

        qdrant.upsert(
            collection_name=_collection_name,
            points=points
        )
        print(f"✅ RAG: Indexed {len(products)} products + {len(knowledge_docs)} knowledge files")
    except Exception as e:
            print(f"⚠️ RAG indexing error: {e}")



def bm25_search(query, top_k=5):

    global _bm25, _bm25_docs

    if not _bm25:
        return []

    tokenized_query = query.lower().split()

    scores = _bm25.get_scores(tokenized_query)

    ranked = sorted(
        zip(_bm25_docs, scores),
        key=lambda x: x[1],
        reverse=True
    )

    return [
        doc
        for doc, score in ranked[:top_k]
        if score > 0
    ]

def search_rag(query: str, n_results: int = 10) -> str:
    """Search RAG using Qdrant."""

    try:
        qdrant = _get_qdrant()
        embedder = _get_embedder()

        
        query_embedding = embedder.encode(query).tolist()
        results = qdrant.search(
            
            collection_name=_collection_name,
            query_vector=query_embedding,
            limit=10
        )

        if not results:
            return ""
         
        bm25_results = bm25_search(query)

        relevant = bm25_results.copy()
        relevant = []

        for hit in results:
            score = hit.score

            if score > 0.35: 
                text = hit.payload.get("text", "")

                if text not in relevant:
                    relevant.append(text)
                

        return "\n\n".join(relevant)
        
           

    except Exception as e:
        print(f"⚠️ RAG search error: {e}")
        return ""