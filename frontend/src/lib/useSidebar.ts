/**
 * A React hook keeping the state of the chat's sidebar.
 */

import { useCallback, useState, useSyncExternalStore } from "react";

/** Screens at least this wide show the sidebar beside the chat; narrower ones in a drawer. */
const WIDE = "(min-width: 768px)";

/** Key in localStorage of whether the sidebar is open on wide screens. */
const OPEN_KEY = "osa-sidebar-open";

/** id of the sidebar's element, for the toggle's aria-controls. */
export const SIDEBAR_ID = "osa-sidebar";

/** Whether the sidebar is shown, and how: beside the chat on wide screens, or in a drawer. */
export interface SidebarState {
  wide: boolean;
  open: boolean;
  toggle: () => void;
  close: () => void;
}

/**
 * Keep the state of the sidebar.
 *
 * On wide screens it is open unless the user has closed it, which is remembered. On narrow
 * screens it is a drawer, closed until the user opens it.
 */
export function useSidebar(): SidebarState {
  const wide = useMediaQuery(WIDE);
  const [openWide, setOpenWide] = useState(() => readOpen());
  const [openNarrow, setOpenNarrow] = useState(false);
  const toggle = useCallback(() => {
    if (wide) {
      setOpenWide((open) => {
        writeOpen(!open);
        return !open;
      });
    } else {
      setOpenNarrow((open) => !open);
    }
  }, [wide]);
  const close = useCallback(() => setOpenNarrow(false), []);
  return { wide, open: wide ? openWide : openNarrow, toggle, close: wide ? noop : close };
}

/** Return whether the media query matches, following changes; true where it can't be checked. */
function useMediaQuery(query: string): boolean {
  const supported = typeof window !== "undefined" && typeof window.matchMedia === "function";
  return useSyncExternalStore(
    useCallback(
      (onChange: () => void) => {
        if (!supported) {
          return noop;
        }
        const media = window.matchMedia(query);
        media.addEventListener("change", onChange);
        return () => media.removeEventListener("change", onChange);
      },
      [query, supported],
    ),
    () => (supported ? window.matchMedia(query).matches : true),
    () => true,
  );
}

function readOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== "false";
  } catch {
    return true;
  }
}

function writeOpen(open: boolean) {
  try {
    localStorage.setItem(OPEN_KEY, String(open));
  } catch {
    // Not remembered, e.g. where storage is disabled
  }
}

function noop() {}
