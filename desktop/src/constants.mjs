export const ROUTE = '/hermes-waltz'
export const STYLE_ID = 'hermes-waltz-styles'
export const MAX_INSTRUCTIONS = 10000
export const MAX_WORKSPACE_DIR = 1024
export const MAX_TRIAGE_MODEL = 200
export const MAX_TRIAGE_PROVIDER = 100
export const MAX_AUTO_ACTIONS = 100
export const MAX_AUTO_ACTION_TITLE = 120
export const MAX_AUTO_ACTION_INSTRUCTION = 3000
export const MAX_TRIAGE_RULES = 100
export const MAX_TRIAGE_RULE_TITLE = 120
export const MAX_TRIAGE_RULE_INSTRUCTION = 3000
export const DEFAULT_TRIAGE_TIMEOUT_SEC = 300
export const MIN_TRIAGE_TIMEOUT_SEC = 10
export const MAX_TRIAGE_TIMEOUT_SEC = 1800
export const RUNS_PAGE_SIZE = 20
export const DEFAULT_BRIEF_INSTRUCTIONS =
  "Summarize today's schedule in chronological order, highlight urgent unread emails and active follow-up timers, and keep the briefing concise."
export const DEFAULT_TRIAGE_INSTRUCTIONS =
  'Interrupt only for time-sensitive or context-switching items (imminent schedule changes, urgent requests, important reservations/deliveries). Stay silent for newsletters, promotions, and routine FYIs.'

export const EMPTY_MODEL_OPTIONS = {
  defaultProvider: '',
  defaultModel: '',
  registeredProviders: [],
}
