import React from "react";
import ReactDOM from "react-dom/client";
import "bootstrap/dist/css/bootstrap.min.css";
import "./styles/cms.css";
import App from "./App";
import { CmsErrorBoundary } from "./components/CmsErrorBoundary";

if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <CmsErrorBoundary>
      <App />
    </CmsErrorBoundary>
  </React.StrictMode>
);
