import os
import logging
from aiohttp import web
import hmac
import hashlib

logger = logging.getLogger('webhook_server')

WEBHOOK_PATH = os.getenv('TOPGG_WEBHOOK_PATH', '/webhook')
WEBHOOK_PASSWORD = os.getenv('TOPGG_WEBHOOK_PASSWORD', '')
WEBHOOK_PORT = int(os.getenv('TOPGG_WEBHOOK_PORT', '8000'))


async def webhook_handler(request, bot):
    """Handle incoming Top.gg webhooks"""
    try:
        # Verify authorization header if password is set
        if WEBHOOK_PASSWORD:
            auth_header = request.headers.get('Authorization', '')
            if auth_header != WEBHOOK_PASSWORD:
                logger.warning(f"Unauthorized webhook attempt from {request.remote}")
                return web.Response(status=401, text="Unauthorized")
        
        # Parse JSON payload
        data = await request.json()
        logger.info(f"Received webhook: {data}")
        
        # Dispatch the vote event to the bot
        bot.dispatch('dbl_vote', data)
        
        return web.Response(status=200, text="OK")
        
    except Exception as e:
        logger.error(f"Error processing webhook: {e}")
        return web.Response(status=500, text="Internal Server Error")


async def health_check(request):
    """Health check endpoint"""
    return web.Response(status=200, text="OK")


def create_webhook_app(bot):
    """Create the webhook web application"""
    app = web.Application()
    
    # Add webhook handler with bot reference
    app.router.add_post(WEBHOOK_PATH, lambda req: webhook_handler(req, bot))
    
    # Add health check endpoint
    app.router.add_get('/health', health_check)
    
    return app


async def start_webhook_server(bot):
    """Start the webhook server"""
    app = create_webhook_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    
    site = web.TCPSite(runner, '0.0.0.0', WEBHOOK_PORT)
    await site.start()
    
    logger.info(f"Webhook server started on port {WEBHOOK_PORT}, path: {WEBHOOK_PATH}")
    return runner
