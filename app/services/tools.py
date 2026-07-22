"""
LangGraph agent tools — these are the functions the LLM can call.
Each tool is a pure async function decorated with @tool.
All tools that need DB access accept a db session passed via RunnableConfig.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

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
