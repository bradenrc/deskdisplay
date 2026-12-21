import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import Display from "./Display";
import "./styles.css";

// One app, two pages: the start page, and /display for a phone or tablet used as the desk display.
const display = window.location.pathname.replace(/\/+$/, "") === "/display";

createRoot(document.getElementById("root")!).render(
  <StrictMode>{display ? <Display /> : <App />}</StrictMode>,
);
