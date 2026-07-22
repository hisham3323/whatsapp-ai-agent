"""
RAG service: embeds product descriptions and performs semantic similarity search.
Uses sentence-transformers locally (no API calls needed for embeddings).
Uses pgvector cosine distance for retrieval.
"""

import logging
from typing import Optional
from sentence_transformers import SentenceTransformer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from app.models.product import Product

logger = logging.getLogger(__name__)

# Model is downloaded on first use (~90MB), cached afterwards
_model: Optional[SentenceTransformer] = None


def get_embedding_model() -> SentenceTransformer:
    """Lazy-load the embedding model (singleton)."""
    global _model
    if _model is None:
        logger.info("Loading embedding model (first-time download may take a moment)...")
        _model = SentenceTransformer("all-MiniLM-L6-v2")
        logger.info("Embedding model loaded.")
    return _model


def embed_text(text: str) -> list[float]:
    """Embed a single string into a 384-dim vector."""
    model = get_embedding_model()
    vector = model.encode(text, normalize_embeddings=True)
    return vector.tolist()


async def search_products(
    db: AsyncSession,
    query: str,
    top_k: int = 5,
    min_stock: int = 0,
) -> list[dict]:
    """
    Semantic search over products using pgvector cosine distance.
    Returns top_k most relevant products with live stock info.
    
    Args:
        db: Async database session
        query: Natural language query from user
        top_k: Number of results to return
        min_stock: Minimum stock quantity filter (0 = include out-of-stock)
    
    Returns:
        List of product dicts with id, name, price, stock_qty, similarity score
    """
    query_vector = embed_text(query)
    
    # pgvector cosine distance operator: <=>
    # Lower distance = more similar. We want ascending order.
    # Note: 1 - distance = similarity (for presentation)
    sql = text("""
        SELECT 
            id,
            stock_code,
            name,
            price,
            stock_qty,
            category,
            1 - (embedding <=> cast(:query_vector AS vector)) AS similarity
        FROM products
        WHERE stock_qty >= :min_stock
          AND embedding IS NOT NULL
        ORDER BY embedding <=> cast(:query_vector AS vector)
        LIMIT :top_k
    """)
    
    result = await db.execute(
        sql,
        {
            "query_vector": str(query_vector),
            "min_stock": min_stock,
            "top_k": top_k,
        }
    )
    
    rows = result.fetchall()
    
    return [
        {
            "id": row.id,
            "stock_code": row.stock_code,
            "name": row.name,
            "price": row.price,
            "stock_qty": row.stock_qty,
            "category": row.category or "General",
            "similarity": round(float(row.similarity), 3),
        }
        for row in rows
    ]


async def get_product_by_id(db: AsyncSession, product_id: int) -> Optional[dict]:
    """Fetch a single product by ID with live stock."""
    result = await db.execute(
        select(Product).where(Product.id == product_id)
    )
    product = result.scalar_one_or_none()
    if not product:
        return None
    return {
        "id": product.id,
        "stock_code": product.stock_code,
        "name": product.name,
        "price": product.price,
        "stock_qty": product.stock_qty,
        "category": product.category or "General",
    }
