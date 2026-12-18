# Zyros boot loader

The desktop HUD loads zyros/hud/index.html and zyros/hud/hud.css directly. Its JavaScript controller is zyros/hud/flux-loader.js. Keep the generated SVG inline so startup works offline without React or Node installed.

Run these commands from the repository root with Node.js and npm installed.

    npm ci
    npm run loader
    npm run check:loader
    npm run test:loader

The last command uses installed Edge. Set BROWSER_CHANNEL to chrome for Chrome. The check compiles TypeScript, compares the embedded HTML to React output and builds the Tailwind demo CSS in build/. Commit the generated index.html with component changes.

The repository already includes the shadcn configuration, TypeScript, React and Tailwind v4 CLI. For a fresh React TypeScript project without this setup, configure @/* to point to the project root, install Tailwind with npm install -D tailwindcss @tailwindcss/cli typescript and add @import "tailwindcss"; to styles/globals.css. Run npx shadcn@latest init in that project and use the aliases in components.json. Create components/ui so the CLI and imports such as @/components/ui/loader-13 resolve to the same reusable components. The cn helper lives in lib/utils.ts.

Use components/ui/demo.tsx for React previews with styles/globals.css. The desktop uses scoped rules in hud.css so Tailwind resets cannot affect other panels.
