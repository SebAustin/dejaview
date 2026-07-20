import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/layout/AppShell";
import { ConnectionStatusProvider } from "./lib/hooks/useConnectionStatus";
import { BoardPage } from "./pages/BoardPage";
import { DetailPage } from "./pages/DetailPage";

function App() {
  return (
    <ConnectionStatusProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<BoardPage />} />
            <Route path="/incidents/:id" element={<DetailPage />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </ConnectionStatusProvider>
  );
}

export default App;
