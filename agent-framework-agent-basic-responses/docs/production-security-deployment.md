# Production Security, Access, Deployment, and Rate-Limit Plan

## Production Deployment Model

Production deployment should be GitOps/CI-CD driven, not manual laptop deployment.

Recommended flow:

1. Developer opens a pull request with agent code, `azure.yaml`, evaluation config, and connector changes.
2. Pull request review verifies code, prompts, tool behavior, and test/eval results.
3. Merge to `main` triggers `.github/workflows/foundry-deploy.yml`.
4. GitHub Actions authenticates to Azure using workload identity federation, not stored passwords.
5. The workflow selects the target `azd` environment, optionally provisions infrastructure, and deploys:
   - `find-my-city-agent`
   - `fmcsa-sales-opportunity-agent`
6. Each successful deploy creates a new immutable Foundry hosted-agent version.
7. Post-deploy smoke tests and evaluations are run before promoting to production users.

Manual `azd deploy` remains acceptable for development only.

## GitHub Environment Variables

Configure these as GitHub environment variables for each deployment environment, for example `dev`, `test`, and `prod`:

| Variable | Purpose |
| --- | --- |
| `AZURE_CLIENT_ID` | Client ID of the federated deployment service principal or managed identity. |
| `AZURE_TENANT_ID` | Azure tenant ID. |
| `AZURE_SUBSCRIPTION_ID` | Azure subscription ID. |
| `AZURE_LOCATION` | Approved Azure region, for example `northcentralus`. |
| `AZURE_AI_MODEL_DEPLOYMENT_NAME` | Model deployment used by both agents, for example `gpt-5.4-mini`. |
| `AZURE_AI_PROJECT_ENDPOINT` | Existing Foundry project endpoint when deploying into an existing project. |
| `FOUNDRY_PROJECT_ENDPOINT` | Runtime project endpoint used by hosted agents. |

Use GitHub environment protection rules for production approvals.

## Azure RBAC And User Access

Users should access the solution through Azure AI Foundry using Entra ID and Foundry RBAC.

Recommended roles:

| User Type | Recommended Access |
| --- | --- |
| Sales user / business reviewer | Foundry User on the project. |
| Agent developer | Foundry User plus repository access. |
| Project admin | Foundry Project Manager or Foundry Owner. |
| CI/CD identity | Least privilege required to deploy hosted agents; typically Foundry User on the Foundry resource/project and Contributor on the resource group only if provisioning infrastructure. |

Production access should be granted at the Foundry project/resource scope, not broad subscription scope unless required.

## Agent Endpoint Security

The hosted-agent endpoints are protected by Azure identity. Production callers should authenticate with Entra ID rather than anonymous keys.

If the agent is exposed through an application UI or API, place that layer behind:

- Entra ID authentication.
- Application role checks for sales users.
- Optional Azure API Management for throttling and request policies.
- Logging of user, request time, agent version, and trace ID.

## Rate Limiting And Cost Controls

Rate limiting should be enforced at multiple layers:

1. Azure OpenAI / Foundry model quota and deployment capacity.
2. Application or API Management throttling if exposing the agent to end users.
3. Scheduled daily batch/routine execution instead of continuous polling.
4. Caching or storing daily FMCSA API results to avoid repeated retrieval.
5. Low `max_samples` for smoke evals and larger evals only before release.
6. Alerts on model requests, tokens, 429 rate-limit errors, and daily spend.

Recommended production limits:

- Limit last-X summary requests to an approved maximum, for example 25 records.
- Restrict evaluation runs in production; run broad evaluations in test/staging.
- Use smaller/cheaper model deployments for deterministic routing if split into separate services later.

## Governance And Hallucination Controls

The production design should preserve these controls:

- FMCSA OOS facts come from the HTTP/REST data tool.
- City/state enrichment comes from the `find-my-city-agent` child agent or approved input evidence.
- If city/state is not verified, the opportunity is routed to Inside Sales Queue.
- The model is instructed not to invent DOT number, OOS date, OOS reason, city, state, salesperson, or source.
- Responses include source, confidence, and status metadata.
- Customer-facing outreach is generated only for routeable records with resolved city/state.
- Unresolved records produce internal review notes, not customer-facing outreach.
- Agent evaluations check routing, grounding, uncertainty preservation, and metadata preservation.

## Auditability

For each production run, retain:

- Agent name and version.
- User or routine that triggered the run.
- FMCSA source URL and query parameters.
- Carrier records returned.
- Child-agent enrichment result.
- Routing decision.
- Outreach or review output.
- Trace ID and evaluation result where applicable.

## 60-Day Business And Technical Metrics

Track:

- Number of new OOS opportunities identified daily.
- Time from OOS posting to sales visibility.
- Percentage routed automatically vs sent to Inside Sales Queue.
- State-routing accuracy from human review.
- Number of outreach scripts generated.
- Salesperson adoption and usage.
- Meetings or opportunities created from OOS leads.
- Pipeline/revenue influenced.
- Hallucination or unsupported-claim rate.
- Model request count, token usage, rate-limit errors, and cost per routed opportunity.
