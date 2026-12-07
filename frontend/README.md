# odin-sequencer-agent frontend

The browser interface of the odin-sequencer agent: a React chat component and hook, published as
the `@dssg/odin-sequencer-agent` library, and the standalone app that the agent serves with
`[web] static_path`.

- `src/lib/`: the library. `protocol.ts` is generated from the agent's WebSocket protocol by
  `npm run protocol` (run it in a Python environment with the agent installed); don't edit it.
- `src/app/`: the standalone app, built into `dist-app/`.

Development, with the agent's web interface running on its default port, 8090:

```
odin-sequencer-agent --config <config> --interface web
npm run dev
```

The Vite dev server proxies `/ws` to the agent. Other commands: `npm test`, `npm run lint`,
`npm run build` (the library into `dist/` and the app into `dist-app/`).
