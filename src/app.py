"""
OAuth Relay
Fetches OAuth2 tokens (e.g., Azure AD) and injects them into upstream requests.

SECURITY_NOTE: This service handles sensitive credentials.
Store CLIENT_SECRET in Kubernetes Secrets, never in code or environment files.
"""

from flask import Flask, request, Response
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import requests
import time
import os
import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Rate limiting configuration
# SECURITY_NOTE: Rate limits help prevent abuse and DoS attacks
RATE_LIMIT_VALUE = os.environ.get("RATE_LIMIT", "100")
RATE_LIMIT = f"{RATE_LIMIT_VALUE} per minute"
RATE_LIMIT_STORAGE = os.environ.get("RATE_LIMIT_STORAGE", "memory://")


def get_client_ip():
    """
    Get the real client IP address, considering proxy headers.
    X-Forwarded-For may contain multiple IPs: client, proxy1, proxy2, ...
    """
    # Check X-Forwarded-For header (set by proxies/ingress)
    x_forwarded_for = request.headers.get('X-Forwarded-For')
    if x_forwarded_for:
        # First IP in the list is the original client
        return x_forwarded_for.split(',')[0].strip()
    
    # Check X-Real-IP header (nginx)
    x_real_ip = request.headers.get('X-Real-IP')
    if x_real_ip:
        return x_real_ip.strip()
    
    # Fallback to remote_addr
    return request.remote_addr or 'unknown'


def log_request_headers():
    """Log relevant headers for debugging IP issues."""
    headers_to_log = ['X-Forwarded-For', 'X-Real-IP', 'X-Forwarded-Host', 
                      'X-Original-Forwarded-For', 'CF-Connecting-IP', 'True-Client-IP']
    header_info = {h: request.headers.get(h, 'not set') for h in headers_to_log}
    header_info['remote_addr'] = request.remote_addr
    return header_info


# Initialize rate limiter
limiter = Limiter(
    key_func=get_client_ip,
    app=app,
    default_limits=[RATE_LIMIT],
    storage_uri=RATE_LIMIT_STORAGE,
    strategy="fixed-window"
)

# Token cache
cache = {"token": None, "expiry": 0}

# Configuration from environment variables
# SECURITY_NOTE: CLIENT_SECRET should be stored in K8s Secrets
TENANT_ID = os.environ.get("TENANT_ID", "XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX")
CLIENT_ID = os.environ.get("CLIENT_ID", "XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX")
CLIENT_SECRET = os.environ.get("CLIENT_SECRET", "")  # <REPLACE_ME> - Set via K8s Secret
RESOURCE = os.environ.get("RESOURCE", "https://xxxxxx")
BACKEND_URL = os.environ.get("BACKEND_URL", "https://your-backend.com")  # <REPLACE_ME>

# Log configuration at startup (executed when gunicorn loads the app)
logger.info(f"OAuth Relay initialized")
logger.info(f"Backend URL: {BACKEND_URL}")
logger.info(f"Rate Limit: {RATE_LIMIT}")


def get_token():
    """
    Get Azure AD access token using client credentials flow.
    Tokens are cached until 5 minutes before expiry.
    """
    # Return cached token if still valid
    if cache["token"] and time.time() < cache["expiry"]:
        logger.debug("Using cached token")
        return cache["token"]
    
    logger.info("Fetching new token from Azure AD")
    
    try:
        # SECURITY_NOTE: Using Azure AD v1.0 endpoint with 'resource' parameter
        resp = requests.post(
            f"https://login.microsoftonline.com/{TENANT_ID}/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "resource": RESOURCE
            },
            timeout=10
        )
        
        if resp.status_code != 200:
            logger.error(f"Token request failed: {resp.status_code} - {resp.text}")
            raise Exception(f"Token request failed with status {resp.status_code}")
        
        data = resp.json()
        cache["token"] = data["access_token"]
        # Cache token until 5 minutes before expiry
        cache["expiry"] = time.time() + int(data.get("expires_in", 3600)) - 300
        
        logger.info("Successfully obtained new token")
        return cache["token"]
        
    except Exception as e:
        logger.error(f"Error fetching token: {str(e)}")
        raise


@app.route('/health', methods=['GET'])
@limiter.exempt
def health():
    """Health check endpoint for Kubernetes probes."""
    return {"status": "healthy"}, 200


@app.route('/ready', methods=['GET'])
@limiter.exempt
def ready():
    """Readiness check - verifies token can be obtained."""
    try:
        get_token()
        return {"status": "ready"}, 200
    except Exception as e:
        return {"status": "not ready", "error": str(e)}, 503


@app.route('/', defaults={'path': ''}, methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'])
@app.route('/<path:path>', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'])
def proxy(path):
    """
    Proxy requests to backend with injected Authorization header.
    """
    # Get source IP for logging
    source_ip = get_client_ip()
    
    # Log request with source IP and debug headers
    header_info = log_request_headers()
    logger.info(
        f"Incoming {request.method} request from IP: {source_ip} | "
        f"Path: /{path} | User-Agent: {request.headers.get('User-Agent', 'unknown')} | "
        f"Headers: {header_info}"
    )
    
    try:
        token = get_token()
        
        # Build target URL
        target_url = f"{BACKEND_URL}/{path}" if path else BACKEND_URL
        
        # Forward query parameters
        if request.query_string:
            target_url = f"{target_url}?{request.query_string.decode('utf-8')}"
        
        # Prepare headers - forward relevant headers, add Authorization
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": request.headers.get("Content-Type", "application/json")
        }
        
        # Forward specific headers if present
        for header in ["Accept", "Accept-Encoding", "X-Request-ID"]:
            if header in request.headers:
                headers[header] = request.headers[header]
        
        logger.info(f"Proxying {request.method} request to {target_url} | Source IP: {source_ip}")
        
        # Make request to backend
        resp = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            data=request.get_data(),
            timeout=30,
            allow_redirects=False
        )
        
        # Build response
        excluded_headers = ['content-encoding', 'content-length', 'transfer-encoding', 'connection']
        response_headers = [(name, value) for name, value in resp.raw.headers.items()
                          if name.lower() not in excluded_headers]
        
        return Response(resp.content, status=resp.status_code, headers=response_headers)
        
    except Exception as e:
        logger.error(f"Proxy error: {str(e)} | Source IP: {source_ip}")
        return {"error": str(e)}, 502


@app.errorhandler(429)
def ratelimit_handler(e):
    """Handle rate limit exceeded errors."""
    source_ip = get_client_ip()
    logger.warning(f"Rate limit is reached for IP: {source_ip} | Limit: {RATE_LIMIT}")
    return {"error": "Rate limit is reached", "message": str(e.description)}, 429


if __name__ == "__main__":
    # SECURITY_NOTE: In production, use gunicorn or uvicorn instead of Flask dev server
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("DEBUG", "false").lower() == "true"
    
    logger.info(f"Starting OAuth Relay on port {port}")
    logger.info(f"Backend URL: {BACKEND_URL}")
    logger.info(f"Tenant ID: {TENANT_ID}")
    logger.info(f"Client ID: {CLIENT_ID}")
    logger.info(f"Rate Limit: {RATE_LIMIT}")
    
    app.run(host="0.0.0.0", port=port, debug=debug)
