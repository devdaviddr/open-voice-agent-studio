import { create } from 'zustand'
import { nextStage, STAGE_IDLE, type StageInput, type StageState } from './stage'

/**
 * The simulated call's shared state (demo-stage plan §2): the test console feeds the call into it,
 * and the console's call bar and the demo stage both read it, so they observe one call.
 */
type CallStore = {
  stage: StageState
  /** The demo stage is an overlay, never a route: the call's peer and audio stay mounted (FR-2). */
  stageOpen: boolean
  /** Side by side, or the call beside the live flow (FR-11). Switching never touches the call. */
  layout: 'side' | 'flow'
  /** The step a pointed-at line belongs to, highlighted on the flow (FR-13). */
  highlight: string | null
  /** Ends the running simulated call exactly as the console's Stop does (FR-3). */
  stopCall: (() => void) | null
  dispatch: (input: StageInput) => void
  openStage: () => void
  closeStage: () => void
  setLayout: (layout: 'side' | 'flow') => void
  setHighlight: (nodeId: string | null) => void
  setStopCall: (stop: (() => void) | null) => void
}

export const useCall = create<CallStore>((set) => ({
  stage: STAGE_IDLE,
  stageOpen: false,
  layout: 'side',
  highlight: null,
  stopCall: null,
  dispatch: (input) => set((s) => ({ stage: nextStage(s.stage, input) })),
  openStage: () => set({ stageOpen: true }),
  closeStage: () => set({ stageOpen: false, highlight: null }),
  setLayout: (layout) => set({ layout }),
  setHighlight: (highlight) => set({ highlight }),
  setStopCall: (stopCall) => set({ stopCall }),
}))
