import "bootstrap/dist/css/bootstrap.min.css";

import { OdinErrorContext } from "@dssg/odin-react";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <OdinErrorContext>
      <App />
    </OdinErrorContext>
  </StrictMode>,
);
