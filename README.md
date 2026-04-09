# OAuth Relay

A lightweight proxy service that automatically fetches OAuth2 tokens (e.g., Azure AD) using client credentials flow and injects them into upstream requests. Useful for integrating services that don't support OAuth2 with protected backend APIs.

## Architecture

```
Client (No Auth) → API Gateway → OAuth Relay → Protected Backend
                                        ↓
                                   OAuth2 Provider
                              (tokens cached ~55 min)
```

## Project Structure

```
oauth-relay/
├── src/
│   ├── app.py              # Main application
│   └── requirements.txt    # Python dependencies
├── chart/                  # Helm chart
│   ├── Chart.yaml
│   ├── values.yaml
│   └── templates/
├── Dockerfile
├── README.md
└── LICENSE
```

## Prerequisites

- Docker
- Kubernetes cluster
- Helm 3.x
- Container Registry (Docker Hub, ACR, GCR, etc.)
- kubectl configured for your cluster

## Configuration

### Helm Values

| Parameter | Description | Default |
|-----------|-------------|---------|
| `image.repository` | Container image repository | `your-registry.example.com/oauth-relay` |
| `image.tag` | Container image tag | Chart appVersion |
| `replicaCount` | Number of replicas | `1` |
| `config.tenantId` | Azure AD tenant ID | `""` |
| `config.clientId` | OAuth2 client ID | `""` |
| `config.clientSecret` | OAuth2 client secret | `""` |
| `config.resource` | OAuth2 resource URI | `""` |
| `config.backendUrl` | Backend URL to proxy to | `""` |
| `config.rateLimit` | Requests per minute | `"100"` |
| `existingSecret` | Use existing secret instead | `""` |
| `autoscaling.enabled` | Enable HPA | `false` |

## Deployment

### 1. Build Docker Image

```bash
# Set your registry
export REGISTRY="your-registry.example.com"
export IMAGE_TAG="1.0.0"

# Build and push image
docker build -t ${REGISTRY}/oauth-relay:${IMAGE_TAG} .
docker push ${REGISTRY}/oauth-relay:${IMAGE_TAG}
```

### 2. Deploy with Helm

#### Option A: Using values file (recommended)

Create a `my-values.yaml`:

```yaml
image:
  repository: your-registry.example.com/oauth-relay
  tag: "1.0.0"

replicaCount: 2

config:
  tenantId: "your-tenant-id"
  clientId: "your-client-id"
  clientSecret: "your-client-secret"  # Use existingSecret for production
  resource: "your-resource-uri"
  backendUrl: "https://your-backend.example.com"
  rateLimit: "100"

autoscaling:
  enabled: true
  minReplicas: 2
  maxReplicas: 5
```

```bash
# Install
helm install oauth-relay ./chart -f my-values.yaml -n your-namespace

# Upgrade
helm upgrade oauth-relay ./chart -f my-values.yaml -n your-namespace
```

#### Option B: Using --set flags

```bash
helm install oauth-relay ./chart \
  --set image.repository=your-registry.example.com/oauth-relay \
  --set image.tag=1.0.0 \
  --set config.tenantId=your-tenant-id \
  --set config.clientId=your-client-id \
  --set config.clientSecret=your-secret \
  --set config.resource=your-resource \
  --set config.backendUrl=https://your-backend.example.com \
  -n your-namespace
```

#### Option C: Using existing secret (production recommended)

```bash
# Create secret manually
kubectl create secret generic oauth-relay-secret \
  --from-literal=TENANT_ID=your-tenant-id \
  --from-literal=CLIENT_ID=your-client-id \
  --from-literal=CLIENT_SECRET=your-secret \
  --from-literal=RESOURCE=your-resource \
  --from-literal=BACKEND_URL=https://your-backend.example.com \
  --from-literal=RATE_LIMIT=100 \
  -n your-namespace

# Install with existing secret
helm install oauth-relay ./chart \
  --set image.repository=your-registry.example.com/oauth-relay \
  --set existingSecret=oauth-relay-secret \
  -n your-namespace
```

### 3. Verify Deployment

```bash
# Check pods
kubectl get pods -n your-namespace -l app.kubernetes.io/name=oauth-relay

# Check service
kubectl get svc -n your-namespace

# View logs
kubectl logs -n your-namespace -l app.kubernetes.io/name=oauth-relay --tail=50
```

### 4. Test

```bash
# Port forward
kubectl port-forward -n your-namespace svc/oauth-relay-oauth-relay 8080:80

# Health check
curl http://localhost:8080/health

# Readiness check
curl http://localhost:8080/ready
```

## Local Development

```bash
cd src

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Set environment variables
export TENANT_ID="your-tenant-id"
export CLIENT_ID="your-client-id"
export CLIENT_SECRET="your-client-secret"
export RESOURCE="your-resource-uri"
export BACKEND_URL="https://your-backend.example.com"

# Run locally
python app.py
```

## Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Liveness probe - returns 200 if service is running |
| `/ready` | GET | Readiness probe - returns 200 if token can be obtained |
| `/*` | ALL | Proxy to backend with injected Authorization header |

## Security Notes

1. **Client Secret**: Never commit secrets to source control. Use `existingSecret` with external secrets management (Vault, AWS Secrets Manager, etc.)

2. **Token Caching**: Tokens are cached for 55 minutes (5 minutes before expiry) to minimize OAuth2 provider calls.

3. **Non-root User**: Container runs as non-root user (UID 1000).

4. **Read-only Filesystem**: Container filesystem is read-only in production.

5. **Rate Limiting**: Built-in rate limiting to prevent abuse.

## Uninstall

```bash
helm uninstall oauth-relay -n your-namespace
```

## License

MIT License - See LICENSE file for details.
