import logging
from fastapi import APIRouter, Request, Query, HTTPException, status, BackgroundTasks
from fastapi.responses import PlainTextResponse
 
from app.core.config import settings
from app.schemas.whatsapp import WhatsAppWebhookPayload
from app.core.database import AsyncSessionLocal
from app.services.ai_service import process_message
from app.services.whatsapp_service import send_whatsapp_message
from app.services.webhook_service import is_message_processed

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/webhook")
async def verify_webhook(
    mode: str = Query(None, alias="hub.mode"),
    token: str = Query(None, alias="hub.verify_token"),
    challenge: str = Query(None, alias="hub.challenge")
):
    if mode and token:
        if mode == "subscribe" and token == settings.WHATSAPP_VERIFY_TOKEN:
            logger.info("Webhook verified successfully.")
            return PlainTextResponse(content=challenge, status_code=status.HTTP_200_OK)
        else:
            logger.warning("Webhook verification failed: Token mismatch.")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="Verification token mismatch"
            )
    
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, 
        detail="Missing parameters"
    )

async def process_and_reply(sender_phone: str, user_text: str):
    """
    Background task to handle the heavy lifting: talking to the agent and sending the reply.
    """
    async with AsyncSessionLocal() as db:
        try:
            # 1. Run the agent (this handles history, tool calls, and DB persistence)
            ai_reply = await process_message(db, sender_phone, user_text)
            
            # 2. Send the reply back to the user
            logger.info(f"Sending reply to {sender_phone}...")
            await send_whatsapp_message(sender_phone, ai_reply)
        except Exception as e:
            logger.error(f"Error in process_and_reply for {sender_phone}: {str(e)}", exc_info=True)
 
@router.post("/webhook")
async def receive_message(payload: WhatsAppWebhookPayload, background_tasks: BackgroundTasks):
    try:
        for entry in payload.entry:
            for change in entry.changes:
                value = change.value
                
                if value.messages:
                    for message in value.messages:
                        msg_id = message.id
                        
                        # 1. Idempotency Check
                        if await is_message_processed(msg_id):
                            continue 
                            
                        # Use from_number attribute based on previous view
                        sender_phone = message.from_number
                        
                        # We only process text messages for now
                        if message.type == "text" and message.text:
                            user_text = message.text.body
                            logger.info(f"New text message from {sender_phone}: {user_text}")
                            
                            # 2. Hand off to background task
                            background_tasks.add_task(process_and_reply, sender_phone, user_text)
                        else:
                            logger.info(f"Received non-text message type: {message.type}. Ignoring for now.")
 
        return {"status": "success"}
    
    except Exception as e:
        logger.error(f"Error processing webhook: {str(e)}")
        return {"status": "error"}