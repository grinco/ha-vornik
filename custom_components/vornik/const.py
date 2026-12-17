"""Constants for the Vornik integration."""

DOMAIN = "vornik"

CONF_URL = "url"
CONF_AUTHORIZATION_URL = "authorization_url"
CONF_TOKEN_URL = "token_url"
CONF_API_KEY = "api_key"
CONF_PROJECT = "project"
DEFAULT_PROJECT = "household"
MCP_PATH = "/api/v1/mcp/companion"

# Stage 2, work (design §15.2): options of a work key's entry.
CONF_WORK_ENABLED = "work_enabled"
CONF_PHONES = "phones"
CONF_NIGHT_ENTITY = "night_entity"
CONF_WORK_DEVICES = "work_devices"
CONF_WORKFLOWS = "workflows"
CONF_PHONE_ONLY = "phone_only"
CONF_DEFAULT_WORKFLOW = "default_workflow"
CONF_TASKS_PER_DAY = "tasks_per_day"
CONF_PUSH_URL = "push_url"
CONF_RESULTS_MAY_ASK = "results_may_ask"  # #5: a result that asks opens the microphone; off by default
PUSH_INTERNAL = "internal"
PUSH_EXTERNAL = "external"
WORK_TOOLS = frozenset({"delegate", "status", "result", "catalog"})
