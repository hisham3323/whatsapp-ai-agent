# WhatsApp AI Sales Agent — Full Upgrade Instructions for LLM Assistant

## IMPORTANT: Read this entire document before writing a single line of code.

---

## Who you are helping

You are helping **Mohammad**, an AI Engineer and backend developer. He is working in **VS Code** on **Windows**, using **PowerShell** as his terminal. He is comfortable with Python, FastAPI, SQLAlchemy, and AI concepts. Give him production-quality code — no shortcuts, no placeholders, no "add your logic here" stubs.

---

## Project overview

Mohammad has a working WhatsApp AI Sales Agent (FastAPI + PostgreSQL + Redis + OpenRouter LLM). The repo is at:

```
https://github.com/hisham3323/whatsapp-ai-agent
```

The project is cloned locally at his machine. The VS Code explorer shows the root folder is called **WHATSAPP_AGENT** and it contains:

```
WHATSAPP_AGENT/
├── alembic/              # DB migration tool (already configured)
├── app/                  # Main FastAPI application (not visible in screenshot but exists)
├── venv/                 # Python virtual environment (already created, NOT yet activated)
├── .env                  # Real env vars (exists locally, not in GitHub)
├── .env.example          # Template
├── .gitignore
├── .python-version
├── alembic.ini
├── body.json
├── docker-compose.yml    # Only has Postgres + Redis services (app Dockerfile missing)
├── Procfile
├── README.md
├── requirements.txt      # Needs new packages added
├── runtime.txt
├── seed_db.py            # Exists but needs to be replaced entirely
```

The `app/` folder (visible in GitHub but collapsed in the screenshot) has this structure:
```
app/
├── api/
│   └── v1/
│       └── webhook.py        # WhatsApp webhook endpoint
├── core/
│   ├── config.py             # Pydantic Settings (reads .env)
│   └── database.py           # SQLAlchemy async engine + session
├── models/
│   ├── message.py            # Message model (conversation history)
│   └── product.py            # Product model (NEEDS UPGRADING)
├── schemas/
│   └── webhook.py            # Pydantic schemas for WhatsApp payloads
├── services/
│   └── ai_service.py         # CURRENT: bare LLM call (NEEDS REPLACING)
└── main.py                   # FastAPI app entry point
```

---

## The problem with the current code

The current `app/services/ai_service.py` does this:
1. Fetches ALL products from Postgres as a raw list
2. Formats them into a string and injects the entire product table into the system prompt
3. Makes a single `openai.chat.completions.create()` call (via OpenRouter)
4. Returns the text response

**This must be completely replaced.** The bot currently has NO tools, NO ability to check live stock, NO ability to hold or reserve items, and NO ability to place orders. It just talks. We are upgrading it to a real LangGraph agent with tool-calling.

---

## The product data

Mohammad has prepared a CSV file called `clean_product_catalog_with_stock.csv`. It has **4,719 rows** with these columns:

```
StockCode,Description,Average_Price,StockQuantity
```

Example rows:
```
21955,DOORMAT UNION JACK GUNS AND ROSES,7.43,38
22150,3 STRIPEY MICE FELTCRAFT,2.19,28
72800B,4 PURPLE FLOCK DINNER CANDLES,2.58,14
21120,*Boombox Ipod Classic,16.98,43
85161,ACRYLIC GEOMETRIC LAMP,18.78,31
```

This is a real UK retail dataset (Online Retail II from Kaggle). Products include home decor, candles, gifts, stationery, garden items, kitchenware, jewellery, seasonal items, etc. Note: some `StockCode` values are duplicated (same product, slightly different description or variant) — this is normal and should be handled during seeding.

**The CSV file is located at the project root:** `clean_product_catalog_with_stock.csv`

---

## Environment setup (PowerShell)

Before any `pip install` or `python` command, Mohammad must activate the virtual environment. In **PowerShell**:

```powershell
# Navigate to project root first (adjust path as needed)
cd C:\path\to\WHATSAPP_AGENT

# Activate venv (PowerShell syntax)
.\venv\Scripts\Activate.ps1

# If PowerShell execution policy blocks this, run first:
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

After activation, the terminal prompt will show `(venv)` at the start.

**All pip install commands below assume the venv is active.**

---

## Step-by-step implementation plan

Work through these steps in order. Complete each step fully before moving to the next. After each step, confirm it works before continuing.

---

### STEP 1 — Install new dependencies

Add these packages to `requirements.txt` (append to existing content, do not remove existing packages):

```
langgraph==0.2.28
langchain==0.3.7
langchain-openai==0.2.9
langchain-community==0.3.7
pgvector==0.3.5
sentence-transformers==3.3.1
numpy==1.26.4
```

Then install in PowerShell (with venv active):

```powershell
pip install -r requirements.txt
```

**Important:** `sentence-transformers` downloads a model on first use (~90MB). This happens automatically. Do not pre-download anything.

---

### STEP 2 — Enable pgvector in PostgreSQL

pgvector is a Postgres extension for storing vector embeddings. It must be enabled before running migrations.

The Postgres container from `docker-compose.yml` uses `postgres:15-alpine`. Run:

```powershell
# Make sure docker-compose is running
docker-compose up -d

# Enable the extension inside the container
docker exec -it whatsapp_agent_db psql -U postgres -d whatsapp_agent -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

Verify it worked:

```powershell
docker exec -it whatsapp_agent_db psql -U postgres -d whatsapp_agent -c "\dx"
```

You should see `vector` in the list of installed extensions.

---

### STEP 3 — Upgrade the Product model

**File to modify:** `app/models/product.py`

**Replace the entire file** with:

```python
from sqlalchemy import Column, Integer, String, Float, Text, DateTime, func
from sqlalchemy.orm import relationship
from app.core.database import Base
from pgvector.sqlalchemy import Vector

class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    stock_code = Column(String(50), index=True)
    name = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    price = Column(Float, nullable=False)
    stock_qty = Column(Integer, default=0)
    category = Column(String(100), nullable=True)
    embedding = Column(Vector(384), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    order_items = relationship("OrderItem", back_populates="product")
    cart_holds = relationship("CartHold", back_populates="product")

    def __repr__(self):
        return f"<Product id={self.id} name={self.name[:30]} stock={self.stock_qty}>"
```

---

### STEP 4 — Create new models: Order and CartHold

**Create file:** `app/models/order.py`

```python
from sqlalchemy import Column, Integer, String, Float, Text, DateTime, ForeignKey, Enum, func
from sqlalchemy.orm import relationship
from app.core.database import Base
import enum

class OrderStatus(str, enum.Enum):
    pending = "pending"
    confirmed = "confirmed"
    cancelled = "cancelled"
    completed = "completed"

class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    customer_phone = Column(String(30), nullable=False, index=True)
    status = Column(Enum(OrderStatus), default=OrderStatus.pending)
    total_price = Column(Float, default=0.0)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    items = relationship("OrderItem", back_populates="order")

class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)

    order = relationship("Order", back_populates="items")
    product = relationship("Product", back_populates="order_items")
```

**Create file:** `app/models/cart_hold.py`

```python
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, func
from sqlalchemy.orm import relationship
from app.core.database import Base

class CartHold(Base):
    __tablename__ = "cart_holds"

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    customer_phone = Column(String(30), nullable=False, index=True)
    quantity = Column(Integer, nullable=False)
    hold_price = Column(Float, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    product = relationship("Product", back_populates="cart_holds")
```

**Update `app/models/__init__.py`** (create it if it does not exist):

```python
from app.models.product import Product
from app.models.message import Message
from app.models.order import Order, OrderItem, OrderStatus
from app.models.cart_hold import CartHold

__all__ = ["Product", "Message", "Order", "OrderItem", "OrderStatus", "CartHold"]
```

---

### STEP 5 — Create a new Alembic migration

```powershell
# With venv active, from project root:
alembic revision --autogenerate -m "add_vector_orders_cart_holds"
```

This generates a new file in `alembic/versions/`. Open it and verify it includes:
- `CREATE EXTENSION IF NOT EXISTS vector` at the top of `upgrade()` — add it manually if not present
- New columns on `products` table: `stock_code`, `stock_qty`, `category`, `embedding`
- New tables: `orders`, `order_items`, `cart_holds`

Add this at the very top of the `upgrade()` function if it is missing:

```python
op.execute("CREATE EXTENSION IF NOT EXISTS vector")
```

Then run:

```powershell
alembic upgrade head
```

Verify success:

```powershell
docker exec -it whatsapp_agent_db psql -U postgres -d whatsapp_agent -c "\dt"
```

You should see: `products`, `messages`, `orders`, `order_items`, `cart_holds`.

---

### STEP 6 — Create the RAG service

**Create file:** `app/services/rag_service.py`

```python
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
```

---

### STEP 7 — Create the agent tools

**Create file:** `app/services/tools.py`

```python
"""
LangGraph agent tools — these are the functions the LLM can call.
Each tool is a pure async function decorated with @tool.
All tools that need DB access accept a db session passed via RunnableConfig.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from langchain_core.tools import tool
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from app.models.product import Product
from app.models.order import Order, OrderItem, OrderStatus
from app.models.cart_hold import CartHold
from app.services.rag_service import search_products, get_product_by_id

logger = logging.getLogger(__name__)

HOLD_TTL_MINUTES = 15


# ─── TOOL 1: Search products by natural language query ───────────────────────

async def tool_search_products(query: str, db: AsyncSession) -> str:
    """
    Search for products using semantic similarity.
    Use this whenever the user asks about a product, category, or item.
    Returns the top matching products with name, price, and stock availability.
    
    Args:
        query: Natural language description of what the user wants
        db: Database session (injected)
    """
    results = await search_products(db, query, top_k=5)
    
    if not results:
        return "No products found matching that query."
    
    lines = ["Here are the most relevant products:\n"]
    for i, p in enumerate(results, 1):
        stock_status = f"{p['stock_qty']} in stock" if p["stock_qty"] > 0 else "OUT OF STOCK"
        lines.append(
            f"{i}. [{p['id']}] {p['name']}\n"
            f"   Price: £{p['price']:.2f} | {stock_status} | Code: {p['stock_code']}"
        )
    
    return "\n".join(lines)


# ─── TOOL 2: Check live stock for a specific product ─────────────────────────

async def tool_check_stock(product_id: int, db: AsyncSession) -> str:
    """
    Check the live stock quantity for a specific product by its ID.
    Use this to confirm availability before holding or ordering.
    
    Args:
        product_id: The product ID (the number in brackets from search results)
        db: Database session (injected)
    """
    product = await get_product_by_id(db, product_id)
    
    if not product:
        return f"Product with ID {product_id} not found."
    
    if product["stock_qty"] <= 0:
        return f"'{product['name']}' is currently OUT OF STOCK."
    
    return (
        f"'{product['name']}' has {product['stock_qty']} units available at £{product['price']:.2f} each."
    )


# ─── TOOL 3: Hold/reserve items for a customer ───────────────────────────────

async def tool_hold_item(
    product_id: int,
    quantity: int,
    customer_phone: str,
    db: AsyncSession,
) -> str:
    """
    Reserve (hold) a quantity of a product for the customer for 15 minutes.
    Use this when the customer says they want to buy something.
    This temporarily reduces the available stock.
    
    Args:
        product_id: The product ID to hold
        quantity: Number of units to hold
        customer_phone: Customer's WhatsApp phone number
        db: Database session (injected)
    """
    # Get product with lock
    result = await db.execute(
        select(Product).where(Product.id == product_id).with_for_update()
    )
    product = result.scalar_one_or_none()
    
    if not product:
        return f"Product ID {product_id} not found."
    
    if product.stock_qty < quantity:
        return (
            f"Sorry, only {product.stock_qty} units of '{product.name}' are available, "
            f"but you requested {quantity}."
        )
    
    # Deduct from live stock
    product.stock_qty -= quantity
    
    # Create hold record
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=HOLD_TTL_MINUTES)
    hold = CartHold(
        product_id=product_id,
        customer_phone=customer_phone,
        quantity=quantity,
        hold_price=product.price,
        expires_at=expires_at,
    )
    db.add(hold)
    await db.commit()
    await db.refresh(hold)
    
    subtotal = product.price * quantity
    return (
        f"✅ Held {quantity}x '{product.name}' for you.\n"
        f"Price: £{product.price:.2f} each | Subtotal: £{subtotal:.2f}\n"
        f"Hold ID: {hold.id} | Expires in {HOLD_TTL_MINUTES} minutes.\n"
        f"Reply 'confirm' to place your order, or the hold will expire automatically."
    )


# ─── TOOL 4: Place a confirmed order from held items ─────────────────────────

async def tool_place_order(
    customer_phone: str,
    notes: Optional[str],
    db: AsyncSession,
) -> str:
    """
    Convert all active cart holds for this customer into a confirmed order.
    Use this when the customer confirms they want to proceed with purchase.
    
    Args:
        customer_phone: Customer's WhatsApp phone number
        notes: Optional delivery notes or special instructions
        db: Database session (injected)
    """
    now = datetime.now(timezone.utc)
    
    # Get all active (non-expired) holds for this customer
    result = await db.execute(
        select(CartHold)
        .where(
            CartHold.customer_phone == customer_phone,
            CartHold.expires_at > now,
        )
    )
    holds = result.scalars().all()
    
    if not holds:
        return (
            "No active holds found for your number. "
            "Please search for products and add them to your cart first."
        )
    
    # Calculate total
    total = sum(h.hold_price * h.quantity for h in holds)
    
    # Create order
    order = Order(
        customer_phone=customer_phone,
        status=OrderStatus.confirmed,
        total_price=total,
        notes=notes,
    )
    db.add(order)
    await db.flush()  # Get order.id before adding items
    
    # Create order items and delete holds
    order_summary_lines = []
    for hold in holds:
        item = OrderItem(
            order_id=order.id,
            product_id=hold.product_id,
            quantity=hold.quantity,
            unit_price=hold.hold_price,
            subtotal=hold.hold_price * hold.quantity,
        )
        db.add(item)
        
        # Get product name for summary
        product = await get_product_by_id(db, hold.product_id)
        product_name = product["name"] if product else f"Product #{hold.product_id}"
        order_summary_lines.append(
            f"  • {hold.quantity}x {product_name} — £{hold.hold_price * hold.quantity:.2f}"
        )
        
        await db.delete(hold)
    
    await db.commit()
    
    summary = "\n".join(order_summary_lines)
    return (
        f"🎉 Order #{order.id} confirmed!\n\n"
        f"Items:\n{summary}\n\n"
        f"Total: £{total:.2f}\n"
        f"We'll process your order shortly. Thank you for shopping with us!"
    )


# ─── TOOL 5: Check order status ──────────────────────────────────────────────

async def tool_get_order_status(customer_phone: str, db: AsyncSession) -> str:
    """
    Look up recent orders for this customer.
    Use when the customer asks about their order or delivery.
    
    Args:
        customer_phone: Customer's WhatsApp phone number
        db: Database session (injected)
    """
    result = await db.execute(
        select(Order)
        .where(Order.customer_phone == customer_phone)
        .order_by(Order.created_at.desc())
        .limit(3)
    )
    orders = result.scalars().all()
    
    if not orders:
        return "No orders found for your number."
    
    lines = []
    for order in orders:
        lines.append(
            f"Order #{order.id} — Status: {order.status.value.upper()}\n"
            f"  Total: £{order.total_price:.2f} | Placed: {order.created_at.strftime('%d %b %Y %H:%M')}"
        )
    
    return "Your recent orders:\n\n" + "\n\n".join(lines)


# ─── TOOL 6: Release expired holds (utility, not called by agent directly) ───

async def release_expired_holds(db: AsyncSession) -> int:
    """
    Background utility: restore stock for expired holds and delete them.
    Call this periodically (e.g. every 5 minutes via a background scheduler).
    Returns the number of holds released.
    """
    now = datetime.now(timezone.utc)
    
    result = await db.execute(
        select(CartHold).where(CartHold.expires_at <= now)
    )
    expired = result.scalars().all()
    
    count = 0
    for hold in expired:
        # Restore stock
        result = await db.execute(
            select(Product).where(Product.id == hold.product_id).with_for_update()
        )
        product = result.scalar_one_or_none()
        if product:
            product.stock_qty += hold.quantity
        await db.delete(hold)
        count += 1
    
    if count:
        await db.commit()
        logger.info(f"Released {count} expired cart holds, stock restored.")
    
    return count
```

---

### STEP 8 — Create the LangGraph agent

**Create file:** `app/services/agent.py`

```python
"""
LangGraph ReAct agent that handles WhatsApp customer conversations.
The agent can search products, check stock, hold items, place orders,
and check order status — all via tool calls to the database.
"""

import logging
from typing import Annotated, Sequence, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langchain_core.tools import StructuredTool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services.tools import (
    tool_search_products,
    tool_check_stock,
    tool_hold_item,
    tool_place_order,
    tool_get_order_status,
)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Layla, a friendly and professional AI sales assistant for an online gift and home decor store.

Your personality:
- Warm, helpful, and conversational — like a knowledgeable shop assistant
- Concise: keep responses short and readable on mobile (WhatsApp)
- Never make up product details, prices, or stock — always use your tools
- Use bullet points and emojis sparingly to make messages readable

Your capabilities:
- Search the product catalog to find what customers want
- Check live stock availability before recommending products
- Hold items so customers don't lose them (15-minute holds)
- Confirm and place orders
- Check order status

Rules:
- ALWAYS use search_products before recommending anything
- ALWAYS check_stock before offering to hold an item
- NEVER invent prices or stock levels
- If stock is low (< 3 units), mention it creates urgency naturally
- If an item is out of stock, suggest alternatives using search_products
- Keep messages under 300 words
- For ambiguous requests, ask one clarifying question

Currency: British Pounds (£)
Store name: Layla's Gift Shop
"""


def create_agent_with_db(db: AsyncSession, customer_phone: str):
    """
    Build and compile a LangGraph ReAct agent with database-aware tools.
    Tools are closures that capture the db session and customer_phone.
    
    Args:
        db: SQLAlchemy async session for this request
        customer_phone: The customer's phone number (used for hold/order tools)
    
    Returns:
        Compiled LangGraph agent ready to invoke
    """

    # ── Build tool closures that inject db and phone ──────────────────────────

    async def search_products_fn(query: str) -> str:
        return await tool_search_products(query=query, db=db)

    async def check_stock_fn(product_id: int) -> str:
        return await tool_check_stock(product_id=product_id, db=db)

    async def hold_item_fn(product_id: int, quantity: int) -> str:
        return await tool_hold_item(
            product_id=product_id,
            quantity=quantity,
            customer_phone=customer_phone,
            db=db,
        )

    async def place_order_fn(notes: str = "") -> str:
        return await tool_place_order(
            customer_phone=customer_phone,
            notes=notes or None,
            db=db,
        )

    async def get_order_status_fn() -> str:
        return await tool_get_order_status(customer_phone=customer_phone, db=db)

    # ── Wrap as LangChain StructuredTools ─────────────────────────────────────

    tools = [
        StructuredTool.from_function(
            coroutine=search_products_fn,
            name="search_products",
            description=(
                "Search the product catalog by natural language query. "
                "Use this first when a customer asks about any product. "
                "Input: query (str) — what the customer is looking for."
            ),
        ),
        StructuredTool.from_function(
            coroutine=check_stock_fn,
            name="check_stock",
            description=(
                "Check live stock quantity for a specific product. "
                "Use this before offering to hold or sell an item. "
                "Input: product_id (int) — the ID shown in search results."
            ),
        ),
        StructuredTool.from_function(
            coroutine=hold_item_fn,
            name="hold_item",
            description=(
                "Reserve (hold) items for the customer for 15 minutes. "
                "Use this when the customer says they want to buy something. "
                "Inputs: product_id (int), quantity (int)."
            ),
        ),
        StructuredTool.from_function(
            coroutine=place_order_fn,
            name="place_order",
            description=(
                "Confirm all held items as a final order. "
                "Use this when the customer confirms they want to proceed. "
                "Input: notes (str, optional) — delivery notes or special requests."
            ),
        ),
        StructuredTool.from_function(
            coroutine=get_order_status_fn,
            name="get_order_status",
            description=(
                "Look up the customer's recent orders. "
                "Use this when the customer asks about their order status or delivery."
            ),
        ),
    ]

    # ── LLM setup (OpenRouter via OpenAI-compatible API) ──────────────────────

    llm = ChatOpenAI(
        model="openai/gpt-4o-mini",           # Adjust model name as per OpenRouter
        openai_api_key=settings.OPENROUTER_API_KEY,
        openai_api_base="https://openrouter.ai/api/v1",
        temperature=0.3,
        max_tokens=512,
    ).bind_tools(tools)

    # ── Agent state ───────────────────────────────────────────────────────────

    class AgentState(TypedDict):
        messages: Annotated[Sequence[BaseMessage], add_messages]

    # ── Node: call LLM ────────────────────────────────────────────────────────

    async def call_llm(state: AgentState):
        messages = state["messages"]
        # Prepend system message if not present
        if not isinstance(messages[0], SystemMessage):
            messages = [SystemMessage(content=SYSTEM_PROMPT)] + list(messages)
        response = await llm.ainvoke(messages)
        return {"messages": [response]}

    # ── Conditional edge: continue if tool call, else end ─────────────────────

    def should_continue(state: AgentState):
        last_message = state["messages"][-1]
        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            return "tools"
        return END

    # ── Build graph ───────────────────────────────────────────────────────────

    tool_node = ToolNode(tools)

    graph = StateGraph(AgentState)
    graph.add_node("llm", call_llm)
    graph.add_node("tools", tool_node)

    graph.set_entry_point("llm")
    graph.add_conditional_edges("llm", should_continue, {"tools": "tools", END: END})
    graph.add_edge("tools", "llm")

    return graph.compile()


async def run_agent(
    user_message: str,
    conversation_history: list[dict],
    db: AsyncSession,
    customer_phone: str,
) -> str:
    """
    Run the sales agent for a single customer message.
    
    Args:
        user_message: The new message from the customer
        conversation_history: List of {"role": "user"|"assistant", "content": str} dicts
        db: SQLAlchemy async database session
        customer_phone: Customer's WhatsApp phone number
    
    Returns:
        Agent's response as a plain string
    """
    agent = create_agent_with_db(db=db, customer_phone=customer_phone)

    # Convert history to LangChain message format
    lc_messages = []
    for msg in conversation_history[-10:]:  # Last 10 messages only
        if msg["role"] == "user":
            lc_messages.append(HumanMessage(content=msg["content"]))
        elif msg["role"] == "assistant":
            lc_messages.append(AIMessage(content=msg["content"]))

    # Append the new user message
    lc_messages.append(HumanMessage(content=user_message))

    try:
        result = await agent.ainvoke({"messages": lc_messages})
        # Extract the last AI message content
        final_message = result["messages"][-1]
        return final_message.content
    except Exception as e:
        logger.error(f"Agent error for {customer_phone}: {e}", exc_info=True)
        return "Sorry, I ran into a problem. Please try again in a moment! 🙏"
```

---

### STEP 9 — Replace ai_service.py

**Replace the entire content of `app/services/ai_service.py`** with:

```python
"""
AI service — entry point called by the webhook handler.
Loads conversation history, runs the LangGraph agent, and saves the response.
"""

import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from app.models.message import Message
from app.services.agent import run_agent

logger = logging.getLogger(__name__)


async def process_message(
    db: AsyncSession,
    customer_phone: str,
    user_message: str,
) -> str:
    """
    Main entry point: load history, run agent, save response.
    
    Args:
        db: Async DB session
        customer_phone: E.164 format phone number e.g. "201234567890"
        user_message: Raw text from WhatsApp
    
    Returns:
        Agent response string to send back via WhatsApp
    """
    # 1. Load last 10 conversation turns from DB
    result = await db.execute(
        select(Message)
        .where(Message.phone_number == customer_phone)
        .order_by(desc(Message.created_at))
        .limit(20)
    )
    raw_messages = result.scalars().all()
    
    # Reverse to chronological order
    conversation_history = [
        {"role": msg.role, "content": msg.content}
        for msg in reversed(raw_messages)
    ]

    # 2. Run the LangGraph agent
    response = await run_agent(
        user_message=user_message,
        conversation_history=conversation_history,
        db=db,
        customer_phone=customer_phone,
    )

    # 3. Save user message and agent response to DB
    user_msg_record = Message(
        phone_number=customer_phone,
        role="user",
        content=user_message,
    )
    assistant_msg_record = Message(
        phone_number=customer_phone,
        role="assistant",
        content=response,
    )
    db.add(user_msg_record)
    db.add(assistant_msg_record)
    await db.commit()

    return response
```

---

### STEP 10 — Check the Message model

Open `app/models/message.py`. It should have `phone_number`, `role`, and `content` fields. If the field names are different (e.g. `sender` instead of `phone_number`), update the field names in the `ai_service.py` above to match. Do not change the model itself to avoid a migration conflict — just align the service to match the existing model.

---

### STEP 11 — Replace seed_db.py

**Replace the entire `seed_db.py` at the project root** with:

```python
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
        await session.execute(text("TRUNCATE products RESTART IDENTITY CASCADE"))
        await session.commit()
        logger.info("Cleared existing products table.")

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
```

Run the seeder:

```powershell
# From project root with venv active:
python seed_db.py
```

This takes 5-10 minutes on first run (embedding 4,700 products). It prints progress every batch. A progress bar will appear. Wait for the final `✅ Seeded` message before continuing.

---

### STEP 12 — Add `description` column to Product model if missing

After reviewing the Product model in Step 3, confirm it has a `description` column. If the migration in Step 5 did not add it (it was already there from the original model as `description = Column(Text, nullable=True)`), you are fine. If not, run another migration:

```powershell
alembic revision --autogenerate -m "add_description_to_products"
alembic upgrade head
```

---

### STEP 13 — Verify the full stack works

**Start the app:**

```powershell
# Make sure docker-compose is running
docker-compose up -d

# Run FastAPI (with venv active)
uvicorn app.main:app --reload --port 8000
```

**Test the webhook manually:**

```powershell
# Send a test POST to simulate a WhatsApp message (body.json is already in the project)
Invoke-WebRequest -Uri "http://localhost:8000/api/v1/webhook" -Method POST -ContentType "application/json" -InFile body.json
```

If `body.json` does not have the right format, use this minimal test payload:

```json
{
  "object": "whatsapp_business_account",
  "entry": [{
    "id": "123456789",
    "changes": [{
      "value": {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": "YOUR_PHONE_NUMBER_ID"},
        "messages": [{
          "id": "wamid.test001",
          "from": "201234567890",
          "timestamp": "1700000000",
          "type": "text",
          "text": {"body": "Hi, do you have any candles?"}
        }]
      },
      "field": "messages"
    }]
  }]
}
```

Watch the terminal logs. You should see:
1. Webhook received
2. Background task started
3. Agent running
4. Tool calls (search_products, check_stock)
5. Agent response logged

---

### STEP 14 — Check the `.env` file

Confirm these variables exist in `.env`:

```env
# Application
PROJECT_NAME="WhatsApp AI Sales Agent"
ENVIRONMENT="development"
DEBUG=True

# OpenRouter API (used as OpenAI-compatible endpoint)
OPENROUTER_API_KEY="sk-or-v1-..."

# WhatsApp Cloud API
WHATSAPP_VERIFY_TOKEN="your_custom_token"
WHATSAPP_ACCESS_TOKEN="your_meta_access_token"
WHATSAPP_PHONE_NUMBER_ID="your_phone_id"
WHATSAPP_API_VERSION="v18.0"

# PostgreSQL
DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/whatsapp_agent"

# Redis
REDIS_URL="redis://localhost:6379/0"
```

Make sure `OPENROUTER_API_KEY` is set and valid — the agent will fail silently without it.

---

### STEP 15 — Add the Dockerfile (missing from project)

**Create file: `Dockerfile`** at project root:

```dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install build dependencies for psycopg2 and sentence-transformers
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-download the embedding model so it's baked into the image
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

**Update `docker-compose.yml`** to include the app service:

```yaml
version: '3.8'

services:
  db:
    image: pgvector/pgvector:pg15   # IMPORTANT: use pgvector image, not plain postgres
    container_name: whatsapp_agent_db
    restart: always
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: whatsapp_agent
    ports:
      - "5432:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data

  redis:
    image: redis:7-alpine
    container_name: whatsapp_agent_redis
    restart: always
    ports:
      - "6379:6379"
    volumes:
      - redis_data:/data

  app:
    build: .
    container_name: whatsapp_agent_app
    restart: always
    depends_on:
      - db
      - redis
    environment:
      DATABASE_URL: postgresql+asyncpg://postgres:postgres@db:5432/whatsapp_agent
      REDIS_URL: redis://redis:6379/0
    env_file:
      - .env
    ports:
      - "8000:8000"

volumes:
  postgres_data:
  redis_data:
```

**Critical note:** The `docker-compose.yml` was using `postgres:15-alpine` which does NOT include pgvector. Change it to `pgvector/pgvector:pg15` which is the official pgvector image with Postgres 15. If you already ran `docker-compose up` with the old image, you need to:

```powershell
docker-compose down -v   # WARNING: this deletes the database volume
docker-compose up -d
# Then re-run migrations and seeder
alembic upgrade head
python seed_db.py
```

---

### STEP 16 — Update `app/core/config.py`

Check that `config.py` exposes `OPENROUTER_API_KEY`. Open the file and confirm. If it uses a different name (e.g. just `OPENROUTER_KEY`), update the import in `agent.py` to match. If `OPENROUTER_API_KEY` is missing entirely, add it to the Settings class:

```python
OPENROUTER_API_KEY: str = ""
```

---

## Final checklist before testing end-to-end

Run through this before calling anything done:

```
[ ] venv activated in PowerShell
[ ] docker-compose up -d (with pgvector/pgvector:pg15 image)
[ ] pgvector extension enabled in Postgres
[ ] alembic upgrade head ran successfully
[ ] All 5 tables exist: products, messages, orders, order_items, cart_holds
[ ] python seed_db.py completed with ✅ message
[ ] OPENROUTER_API_KEY is set in .env
[ ] uvicorn app.main:app --reload starts without errors
[ ] Test POST to webhook returns 200 and agent responds in logs
```

---

## Common errors and fixes

**`ImportError: No module named 'pgvector'`**
→ Run `pip install pgvector==0.3.5` with venv active.

**`sqlalchemy.exc.ProgrammingError: type "vector" does not exist`**
→ The pgvector extension is not enabled. Run: `docker exec -it whatsapp_agent_db psql -U postgres -d whatsapp_agent -c "CREATE EXTENSION IF NOT EXISTS vector;"`

**`openai.AuthenticationError`**
→ `OPENROUTER_API_KEY` is missing or wrong in `.env`. Double-check the key starts with `sk-or-v1-`.

**`sentence_transformers` takes forever on first run**
→ Normal. The model (~90MB) downloads once and is cached in `~/.cache/torch/sentence_transformers/`. Subsequent runs are instant.

**`alembic.util.exc.CommandError: Can't locate revision`**
→ Run `alembic history` to see what's applied, then `alembic upgrade head` again.

**`asyncpg.exceptions.UndefinedTableError: relation "products" does not exist`**
→ Migrations haven't run. Run `alembic upgrade head`.

**PowerShell `Activate.ps1 cannot be loaded`**
→ Run `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser` and try again.

**`TRUNCATE products RESTART IDENTITY CASCADE` fails with foreign key error in seeder**
→ Order `TRUNCATE cart_holds, order_items, orders, products RESTART IDENTITY` instead.

---

## What NOT to do

- Do not edit files inside `venv/` — that is the virtual environment, not project code
- Do not commit `.env` to git — it contains real secrets
- Do not change `alembic.ini` — it's already configured for this project
- Do not use `asyncio.run()` inside FastAPI route handlers — the app is already async
- Do not import `settings` inside `seed_db.py` via `from app.core.config import settings` unless you are sure the full app context loads correctly — the seed script uses `dotenv` directly to be safe

---

## Architecture summary (for your reference)

```
WhatsApp → Meta Cloud API → POST /api/v1/webhook
                                    │
                              200 OK immediately
                                    │
                          BackgroundTask.process_message()
                                    │
                          ┌─────────▼──────────┐
                          │  ai_service.py      │
                          │  Load history (DB)  │
                          └─────────┬──────────┘
                                    │
                          ┌─────────▼──────────┐
                          │  agent.py           │
                          │  LangGraph ReAct    │
                          │  OpenRouter LLM     │
                          └─────────┬──────────┘
                           ┌────────┼────────────────┐
                    ┌──────▼──┐ ┌───▼────┐ ┌────────▼───┐
                    │ search_ │ │ hold_  │ │ place_     │
                    │products │ │ item   │ │ order      │
                    │ (RAG)   │ │ (DB)   │ │ (DB)       │
                    └──────┬──┘ └───┬────┘ └────────┬───┘
                           │        │                │
                    ┌──────▼────────▼────────────────▼───┐
                    │          PostgreSQL + pgvector       │
                    │  products | orders | cart_holds      │
                    └──────────────────────────────────────┘
                                    │
                          Response text
                                    │
                    Meta Cloud API → Customer WhatsApp
```
