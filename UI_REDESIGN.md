# TechNext Indigo Slate UI refresh

This branch starts from the verified PostgreSQL/Render staging commit edbe40f.
It changes React source and CSS only. No backend, database, API configuration,
permission policy, send mode, or deployment settings are changed.

- Indigo / charcoal / slate palette, high-contrast light and dark themes.
- Self-hosted Instrument Sans and JetBrains Mono (existing dependencies).
- Consistent local outline icons, branded login and password reveal.
- Refined dashboard using existing API results, actual score distribution,
  latest recorded integration probes, priority table, and sending safeguards.
- Compact lead filters with reset, clear import steps, plain-text draft preview,
  integration cards, and responsive layout improvements.
- No external icon/font runtime services or new package dependencies.
- Metrics represent loaded results, not global historical analytics.

## Build and test locally
```powershell
cd frontend
npm ci
npm test
npm run build:install
cd ..
python -m unittest -v backend_test openai_test postgres_adapter_test
python app.py
```

The commit contains source changes only; the existing static bundle is deliberately
unchanged until a successful local Vite build. Do not deploy the UI branch until
the generated static assets are reviewed and committed. Test login/logout,
theme switching, small and large screens, lead filters/reset, drawer, imports,
draft edit/preview, approve/reject and simulated send, history, settings,
suppression and role restrictions. Keep DRY_RUN and current staging safeguards.
No real email is needed to test the redesign.
