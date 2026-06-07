import logging
import httpx
from app.core.config import settings
from app.services.db_service import save_message, get_conversation_history

logger = logging.getLogger(__name__)

async def generate_ai_response(
    user_message: str, 
    system_prompt: str, 
    user_phone: str, 
    model: str = "mistralai/Mistral-7B-Instruct-v0.2" 
) -> str:
    """
    Calls Hugging Face Inference API and uses the PostgreSQL database for permanent memory.
    """
    # Changed from OPENROUTER_API_KEY to HUGGINGFACE_API_KEY
    if not settings.HUGGINGFACE_API_KEY:
        logger.warning("HUGGINGFACE_API_KEY is missing.")
        return "I am currently under maintenance. Please check back later!"

    # 1. Save the user's incoming message to the database immediately
    await save_message(user_phone, "user", user_message)

    # 2. Fetch the user's permanent history from the database
    history = await get_conversation_history(user_phone)

    # Updated to the Hugging Face Serverless Inference Chat URL
    url = "https://api-inference.huggingface.co/v1/chat/completions"
    
    headers = {
        "Authorization": f"Bearer {settings.HUGGINGFACE_API_KEY}",
        "Content-Type": "application/json"
    }
    
    # 3. Combine the System Prompt with the database history
    messages_payload = [{"role": "system", "content": system_prompt}] + history
    
    payload = {
        "model": model,
        "messages": messages_payload 
    }
    
    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, headers=headers, json=payload, timeout=30.0)
            response.raise_for_status() 
            data = response.json()
            
            ai_reply = data["choices"][0]["message"]["content"].strip()
            
            # 4. Save the AI's reply to the database so it remembers what it said
            await save_message(user_phone, "assistant", ai_reply)
            
            return ai_reply
            
        except Exception as e:
            logger.error(f"Error in AI service: {e}")
            return "Something went wrong on my end! Please hold on."