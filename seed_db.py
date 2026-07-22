"""
Database seeder.
Reads clean_product_catalog_with_stock.csv, embeds each product description,
and upserts all records into the products table.

Run from project root (with venv active):
    python seed_db.py

Takes ~5-10 minutes on first run (embedding 4,700 products).
Progress is printed every 100 records.
"""

import asyncio
import csv
import logging
import os
import re
from pathlib import Path

from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

# ── Inline settings (avoids importing FastAPI app context) ────────────────────
from dotenv import load_dotenv
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("DATABASE_URL not set in .env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

CSV_PATH = Path(__file__).parent / "clean_product_catalog_with_stock.csv"


def infer_category(name: str) -> str:
    """Rule-based category assignment from product name keywords."""
    name_upper = name.upper()
    if any(w in name_upper for w in ["CANDLE", "T-LIGHT", "TLIGHT", "WICKER", "LANTERN"]):
        return "Candles & Lighting"
    if any(w in name_upper for w in ["BAG", "RUCKSACK", "PURSE", "TOTE", "WALLET"]):
        return "Bags & Accessories"
    if any(w in name_upper for w in ["NECKLACE", "BRACELET", "EARRING", "RING", "JEWEL", "BROOCH"]):
        return "Jewellery"
    if any(w in name_upper for w in ["MUG", "CUP", "PLATE", "BOWL", "TEAPOT", "JAR", "BOTTLE"]):
        return "Kitchen & Dining"
    if any(w in name_upper for w in ["CLOCK", "FRAME", "MIRROR", "SHELF", "CABINET", "DRAWER"]):
        return "Home Decor"
    if any(w in name_upper for w in ["CAKE", "BAKING", "COOKIE", "DOILY", "CASE"]):
        return "Baking & Kitchen"
    if any(w in name_upper for w in ["PENCIL", "PEN", "NOTEBOOK", "JOURNAL", "STICKER", "STAMP", "WRAP"]):
        return "Stationery & Paper"
    if any(w in name_upper for w in ["GARDEN", "PLANTER", "ZINC", "OUTDOOR"]):
        return "Garden & Outdoor"
    if any(w in name_upper for w in ["CHRISTMAS", "ADVENT", "XMAS", "SANTA", "YULETIDE"]):
        return "Christmas & Seasonal"
    if any(w in name_upper for w in ["EASTER", "EGG", "BUNNY", "CHICK"]):
        return "Easter & Seasonal"
    if any(w in name_upper for w in ["TOY", "GAME", "PUPPET", "SKITTLE", "BALLOON"]):
        return "Toys & Games"
    if any(w in name_upper for w in ["LIGHTS", "FAIRY", "GARLAND", "BUNTING"]):
        return "Party & Decoration"
    return "Home & Gifts"


async def seed():
    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    logger.info(f"Reading {CSV_PATH} ...")
    
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    
    logger.info(f"Loaded {len(rows)} rows from CSV.")

    # ── Load embedding model ──────────────────────────────────────────────────
    logger.info("Loading embedding model (sentence-transformers/all-MiniLM-L6-v2)...")
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer("all-MiniLM-L6-v2")
    logger.info("Model loaded.")

    # ── Deduplicate by (stock_code, description) to avoid exact duplicates ────
    seen = set()
    unique_rows = []
    for row in rows:
        key = (row["StockCode"].strip(), row["Description"].strip().upper())
        if key not in seen:
            seen.add(key)
            unique_rows.append(row)
    
    logger.info(f"After deduplication: {len(unique_rows)} unique products.")

    # ── Batch embed all descriptions ──────────────────────────────────────────
    logger.info("Computing embeddings (this may take several minutes)...")
    descriptions = [row["Description"].strip() for row in unique_rows]
    
    # Batch size of 64 is efficient for MiniLM
    all_embeddings = []
    batch_size = 64
    for i in range(0, len(descriptions), batch_size):
        batch = descriptions[i : i + batch_size]
        embeddings = model.encode(batch, normalize_embeddings=True, show_progress_bar=False)
        all_embeddings.extend(embeddings.tolist())
        if (i // batch_size) % 10 == 0:
            logger.info(f"  Embedded {min(i + batch_size, len(descriptions))}/{len(descriptions)}")
    
    logger.info("All embeddings computed. Inserting into database...")

    # ── Clear existing products and re-seed ───────────────────────────────────
    async with async_session() as session:
        # Cascade to clear linked tables if they have data
        await session.execute(text("TRUNCATE cart_holds, order_items, orders, products RESTART IDENTITY CASCADE"))
        await session.commit()
        logger.info("Cleared existing product and order tables.")

    # ── Insert in batches ─────────────────────────────────────────────────────
    insert_sql = text("""
        INSERT INTO products (stock_code, name, price, stock_qty, category, embedding, description)
        VALUES (:stock_code, :name, :price, :stock_qty, :category, cast(:embedding AS vector), :description)
    """)

    async with async_session() as session:
        batch = []
        for i, (row, embedding) in enumerate(zip(unique_rows, all_embeddings)):
            try:
                price = float(row["Average_Price"])
                stock_qty = int(row["StockQuantity"])
            except (ValueError, KeyError):
                continue

            name = row["Description"].strip()
            stock_code = row["StockCode"].strip()
            category = infer_category(name)

            batch.append({
                "stock_code": stock_code,
                "name": name,
                "price": round(price, 2),
                "stock_qty": stock_qty,
                "category": category,
                "embedding": str(embedding),
                "description": name,  # Using name as description (no separate desc in CSV)
            })

            if len(batch) >= 200:
                await session.execute(insert_sql, batch)
                await session.commit()
                logger.info(f"  Inserted {i + 1}/{len(unique_rows)} products...")
                batch = []

        if batch:
            await session.execute(insert_sql, batch)
            await session.commit()

    logger.info(f"✅ Seeded {len(unique_rows)} products successfully.")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())