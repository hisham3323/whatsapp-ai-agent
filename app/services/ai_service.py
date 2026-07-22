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
    # 1. Load last 10 conversation turns from DB (limit 20 to get 10 user/assistant turns)
    result = await db.execute(
        select(Message)
        .where(Message.phone_number == customer_phone)
        .order_by(desc(Message.timestamp))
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