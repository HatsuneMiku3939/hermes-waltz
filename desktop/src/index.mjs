import { PALETTE_AREA, ROUTES_AREA, SIDEBAR_NAV_AREA, host } from '@hermes/plugin-sdk'
import { jsx } from 'react/jsx-runtime'
import { ROUTE } from './constants.mjs'
import { installStyles } from './styles.mjs'
import { WaltzPage } from './components/WaltzPage.mjs'

export default {
  id: 'hermes-waltz',
  name: 'Hermes Waltz',
  register(ctx) {
    if (typeof ctx.onDispose === 'function') {
      ctx.onDispose(installStyles())
    } else {
      installStyles()
    }

    const contributions = [
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: ROUTE, label: 'Waltz', codicon: 'bell' },
      },
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: ROUTE },
        render: () => jsx(WaltzPage, { ctx }),
        title: 'Waltz',
      },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: 'hermes-waltz.open',
          label: 'Open Hermes Waltz',
          keywords: ['waltz', 'hermes-waltz', 'proactive', 'brief', 'followup', 'inbox'],
          run: () => host.navigate(ROUTE),
        },
      },
    ]

    if (typeof ctx.registerMany === 'function') {
      ctx.registerMany(contributions)
    } else if (typeof ctx.register === 'function') {
      for (const item of contributions) {
        ctx.register(item)
      }
    }
  },
}
