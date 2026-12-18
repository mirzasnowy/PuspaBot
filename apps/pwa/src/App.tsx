import type { PuspaBootstrap, ScreenName } from "./api/bootstrap";
import { ChatScreen } from "./screens/ChatScreen";
import { TasksScreen } from "./screens/TasksScreen";
import { ModulesScreen } from "./screens/ModulesScreen";
import { MemoryScreen } from "./screens/MemoryScreen";
import { SettingsScreen } from "./screens/SettingsScreen";
import { LoginScreen } from "./screens/LoginScreen";
import { OfflinePill } from "./components/Nav";

/**
 * Shell demo: hanya 5 tab yang dirender (Beranda/Aktivitas/
 * Memori/Modul/Pengaturan). Layar P2/setengah jadi (ruang,
 * galeri, mockup, hub, diagnostik, persona, kantor, live,
 * replay, artefak, insights, pagi, wiki, onboarding, konektor)
 * tidak ditampilkan; URL lamanya jatuh ke Beranda supaya UI
 * tidak terlihat lebih mampu dari backend.
 */
export function App({ bootstrap, screen }: { bootstrap: PuspaBootstrap; screen: ScreenName }) {
  if (screen === "login") {
    return <LoginScreen bootstrap={bootstrap} />;
  }
  let content;
  switch (screen) {
    case "tasks":
      content = <TasksScreen bootstrap={bootstrap} />;
      break;
    case "modules":
      content = <ModulesScreen bootstrap={bootstrap} />;
      break;
    case "memory":
      content = <MemoryScreen bootstrap={bootstrap} />;
      break;
    case "settings":
      content = <SettingsScreen bootstrap={bootstrap} />;
      break;
    default:
      content = <ChatScreen bootstrap={bootstrap} />;
      break;
  }
  return (
    <>
      <OfflinePill />
      {content}
    </>
  );
}
