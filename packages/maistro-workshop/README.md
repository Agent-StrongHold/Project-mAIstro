# maistro-workshop

The Workshop frontend — the one React SPA for mAIstro's Workshop.

This package is being populated from `packages/hive-conductor/frontend/src` as
hive-conductor's backend is retired into `maistro-server`. Until that move
lands, the live sources remain under `packages/hive-conductor/frontend/` and
this directory holds only the target skeleton.

Layout once populated:

    frontend/
      src/        React app (pages, components, lib, api)
      dist/       production build, served by maistro-server
      public/
      package.json
      vite.config.ts   dev proxy targets maistro-server (localhost:8000)
