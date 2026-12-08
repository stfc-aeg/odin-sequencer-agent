import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);

// The sidebar remembers whether it is open
afterEach(() => localStorage.clear());
