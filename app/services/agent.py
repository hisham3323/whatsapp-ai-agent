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
        
        # Diagnostic: Log last 2 messages
        last_two = messages[-2:] if len(messages) >= 2 else messages
        for i, msg in enumerate(last_two):
            logger.info(f"--- Message {i+1} ({type(msg).__name__}) ---\n{msg.content[:500]}")
            
        response = await llm.ainvoke(messages)
        return {"messages": [response]}

    # ── Conditional edge: continue if tool call, else end ─────────────────────

    def should_continue(state: AgentState):
        last_message = state["messages"][-1]
        
        # Diagnostic: Log tool calls
        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            logger.info(f"Edge: Transitioning to TOOLS. Tool calls: {last_message.tool_calls}")
            return "tools"
            
        logger.info("Edge: Transitioning to END.")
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
