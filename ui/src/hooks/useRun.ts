import { useCallback, useEffect, useRef, useState } from 'react'
import {
  fetchRunStatus,
  startRun,
  type JobPhase,
  type RunGraphPayload,
  type RunNodeJson,
  type RunSummaryJson,
} from '../api'
import { summarize } from '../workflow/runLog'

export type RunPhase = 'idle' | 'starting' | 'running' | 'success' | 'error'

export interface RunState {
  phase: RunPhase
  jobId: string | null
  /** Raw job status from the engine. */
  status: JobPhase
  nodes: RunNodeJson[]
  summary: RunSummaryJson | null
  error: string | null
  errorHint: string | null
  log: string[]
  startedAt: number | null
}

const IDLE: RunState = {
  phase: 'idle',
  jobId: null,
  status: 'pending',
  nodes: [],
  summary: null,
  error: null,
  errorHint: null,
  log: [],
  startedAt: null,
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return 'Something went wrong while running the workflow.'
}

/** Start a run, poll its status to completion, and keep the per-node log.
 *
 * One run at a time: `busy` guards the Run button, so a double click cannot
 * submit two jobs. Polling stops on success/error and on unmount. */
export function useRun() {
  const [state, setState] = useState<RunState>(IDLE)
  const inFlight = useRef(false)

  const start = useCallback(async (graph: RunGraphPayload) => {
    if (inFlight.current) return
    inFlight.current = true
    setState({ ...IDLE, phase: 'starting', startedAt: Date.now() })
    try {
      const res = await startRun(graph)
      setState((prev) => ({
        ...prev,
        phase: 'running',
        status: 'running',
        jobId: res.job_id,
      }))
    } catch (error) {
      inFlight.current = false
      setState({
        ...IDLE,
        phase: 'error',
        error: messageOf(error),
      })
    }
  }, [])

  useEffect(() => {
    if (state.phase !== 'running' || !state.jobId) return
    const jobId = state.jobId
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const tick = () => {
      fetchRunStatus(jobId)
        .then((body) => {
          if (cancelled) return
          const nodes = body.nodes ?? []
          const phase: RunPhase =
            body.status === 'success'
              ? 'success'
              : body.status === 'error'
                ? 'error'
                : 'running'
          setState((prev) => ({
            ...prev,
            phase,
            status: body.status,
            nodes,
            summary: body.summary ?? summarize(nodes),
            error: body.error,
            errorHint: body.error_hint,
            log: body.log ?? [],
          }))
          if (phase === 'running') {
            timer = setTimeout(tick, 300)
          } else {
            inFlight.current = false
          }
        })
        .catch((error: unknown) => {
          if (cancelled) return
          inFlight.current = false
          setState((prev) => ({ ...prev, phase: 'error', error: messageOf(error) }))
        })
    }

    timer = setTimeout(tick, 180)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [state.phase, state.jobId])

  const reset = useCallback(() => {
    inFlight.current = false
    setState({ ...IDLE })
  }, [])

  const busy = state.phase === 'starting' || state.phase === 'running'
  return { state, start, reset, busy }
}
