# CI/CD Pipeline & Build Standards

> **Architecture Principle**: Heavy computation, minification, tree-shaking, and production artifact generation belong in remote automated CI/CD runners, **never** on the local developer workstation.

---

## 1. Local vs. Remote Division of Labor

| Verification Tier | Local Machine (HP ProBook 4GB RAM) | Remote CI/CD Runner (GitHub Actions / Cloud) |
| :--- | :--- | :--- |
| **Type Checking** | `npx tsc --noEmit` (fast, single-pass) | Full matrix type-check |
| **Linting & Formatting** | Targeted file checks (`biome check`, `eslint <file>`) | Full project repository linting |
| **Tests** | Targeted unit tests on changed files only | Full unit, integration, and e2e test suite |
| **Bundling & Minification** | **HARD BLOCKED / DENIED** (`npm run build`, `pnpm build`) | Production builds (`npm run build`, Next.js export, Vite bundle) |
| **Artifact Deploy** | Git push triggering webhook | Automated preview / production deployment |

---

## 2. Local Build Prohibition

- **Never execute production builds locally**:
  Commands such as `npm run build`, `pnpm build`, `yarn build`, `next build`, and `cargo build --release` are strictly denied on this machine to prevent CPU overheating and memory exhaustion (`kswapd0` thrashing).
- **Fast Local Verification**:
  - TypeScript: `npx tsc --noEmit`
  - Python: `mypy <file>` or `ruff check <file>`
  - Hot Module Reload (HMR): Rely on the active development server for visual confirmation.

---

## 3. Mandatory CI/CD Pipeline Setup for New Projects (`/init`)

Whenever initializing a new project or repository:
1. **Create GitHub Actions Workflow Directory**:
   Ensure `.github/workflows/` exists.
2. **Scaffold Standard CI Pipeline (`.github/workflows/ci.yml`)**:
   Include:
   - Automated checkout with caching (`actions/setup-node` or language equivalent).
   - Fast lint and type-check steps.
   - Remote production build verification (`npm run build`).
   - Automated test suite execution.
3. **Reference This Standard**:
   Ensure the project's root `AGENTS.md` explicitly includes:
   ```markdown
   ## CI/CD Standards
   - This project inherits CI/CD standards from `CICD.md`.
   - Local builds (`npm run build`) are strictly forbidden; production compilation is offloaded to `.github/workflows/ci.yml`.
   ```
