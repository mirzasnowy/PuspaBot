import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import { currentScreen, readBootstrap } from "./api/bootstrap";
import { requiredAgentName } from "./state/names";
import { Nav } from "./components/Nav";
import { App } from "./App";
import { loadCatalog } from "./state/language";

// Bahasa tersimpan (per user di server, tamu showcase di
// localStorage) dimuat sebelum render pertama selesai.
void loadCatalog();

const bootstrap = readBootstrap();
const screen = currentScreen(bootstrap);
const pendingApprovals = (bootstrap.approvals ?? []).filter(
  (a) => a.status === "pending",
).length;
const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <div className={screen === "login" ? "app-shell app-shell--login" : "app-shell"}>
        <Nav
          current={screen}
          botName={requiredAgentName(bootstrap.agents ?? [])}
          pendingApprovals={pendingApprovals}
          deploymentMode={bootstrap.demo?.deployment_mode}
        />
        <main>
          <App bootstrap={bootstrap} screen={screen} />
        </main>
      </div>
    </StrictMode>,
  );
}

// Demo-first: tidak ada dinding onboarding. Pengguna baru langsung
// masuk Beranda (mode demo tanpa API key); memasukkan key adalah
// pilihan di Pengaturan, bukan gerbang masuk.
