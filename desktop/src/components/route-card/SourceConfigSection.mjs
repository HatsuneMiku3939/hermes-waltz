import { Checkbox } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { CollapsibleSection } from '../CollapsibleSection.mjs'
import { CustomConnectorsSection } from './CustomConnectorsSection.mjs'
import { GmailSourceSubpanel } from './sources/GmailSourceSubpanel.mjs'
import { GoogleCalendarSourceSubpanel } from './sources/GoogleCalendarSourceSubpanel.mjs'
import { GoogleTasksSourceSubpanel } from './sources/GoogleTasksSourceSubpanel.mjs'
import { LinearSourceSubpanel } from './sources/LinearSourceSubpanel.mjs'
import { NotionSourceSubpanel } from './sources/NotionSourceSubpanel.mjs'

export function SourceConfigSection({
  routeId,
  draft,
  updateDraft,
  allSourceOptions,
  toggleSource,
  inboxSourcesSummary,
  customConnectorsSummary,
  sectionsOpen,
  toggleSection,
  updateCustomSource,
  removeCustomSource,
  newConnector,
  setNewConnector,
  connectorFeedback,
  setConnectorFeedback,
  handleAddConnectorSource,
}) {
  const gcalEnabled = draft.sources.includes('googlecalendar')
  const gmailEnabled = draft.sources.includes('gmail')
  const gtEnabled = draft.sources.includes('googletasks')
  const linearEnabled = draft.sources.includes('linear')
  const notionEnabled = draft.sources.includes('notion')

  return jsxs(CollapsibleSection, {
    title: 'Inbox Sources',
    summary: inboxSourcesSummary,
    open: sectionsOpen.inboxSources,
    onToggle: () => toggleSection('inboxSources'),
    children: [
      jsx('div', {
        className: 'hw-source-list',
        children: allSourceOptions.map((sourceName) => {
          const checked = draft.sources.includes(sourceName)
          return jsxs(
            'label',
            {
              className: 'hw-source-chip',
              children: [
                jsx(Checkbox, {
                  checked,
                  onCheckedChange: (val) => toggleSource(sourceName, Boolean(val)),
                  'aria-label': `Enable ${sourceName} for ${routeId}`,
                }),
                jsx('span', { children: sourceName }),
              ],
            },
            sourceName
          )
        }),
      }),

      gcalEnabled ? jsx(GoogleCalendarSourceSubpanel, { routeId, draft, updateDraft }) : null,
      gmailEnabled ? jsx(GmailSourceSubpanel, { routeId, draft, updateDraft }) : null,
      gtEnabled ? jsx(GoogleTasksSourceSubpanel, { routeId, draft, updateDraft }) : null,
      linearEnabled ? jsx(LinearSourceSubpanel, { routeId, draft, updateDraft }) : null,
      notionEnabled ? jsx(NotionSourceSubpanel, { routeId, draft, updateDraft }) : null,

      jsx(CustomConnectorsSection, {
        summary: customConnectorsSummary,
        open: sectionsOpen.customConnectors,
        onToggle: () => toggleSection('customConnectors'),
        customSources: draft.customSources,
        updateCustomSource,
        removeCustomSource,
        newConnector,
        setNewConnector,
        connectorFeedback,
        setConnectorFeedback,
        handleAddConnectorSource,
      }),
    ],
  })
}
