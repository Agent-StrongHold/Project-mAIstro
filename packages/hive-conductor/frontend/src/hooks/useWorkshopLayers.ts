/** React 19 hooks subscribing cleanly to the 4 Workshop UI layers
 * (`Look`, `Frame`, `HomeSpaces/Views`, `Assist`) via `useSyncExternalStore`. */

import { useSyncExternalStore } from "react";
import { getLookSnapshot, subscribeLooks, type LookSnapshot } from "../lib/looks";
import { getFrameSnapshot, subscribeFrame, type FrameId } from "../lib/frames";
import { getAssistSnapshot, subscribeAssist, type AssistPreferences } from "../lib/assist";
import {
  getHomeSpacesSnapshot,
  subscribeHomeSpaces,
  type HomeSpacesSnapshot,
} from "../lib/homeSpaces";

export function useLook(): LookSnapshot {
  return useSyncExternalStore(subscribeLooks, getLookSnapshot, getLookSnapshot);
}

export function useFrame(): FrameId {
  return useSyncExternalStore(subscribeFrame, getFrameSnapshot, getFrameSnapshot);
}

export function useAssist(): AssistPreferences {
  return useSyncExternalStore(subscribeAssist, getAssistSnapshot, getAssistSnapshot);
}

export function useHomeSpaces(): HomeSpacesSnapshot {
  return useSyncExternalStore(subscribeHomeSpaces, getHomeSpacesSnapshot, getHomeSpacesSnapshot);
}
