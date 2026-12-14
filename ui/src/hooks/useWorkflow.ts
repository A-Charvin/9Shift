import { useCallback, useRef } from 'react'
import {
  addEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
  type XYPosition,
} from '@xyflow/react'
import type { NodeDescribe, PortSpecJson } from '../api'
import { asSchema, defaultsFromSchema } from '../workflow/params'
import { autoLayout } from '../workflow/layout'
import { avoidOverlap, type Bounds } from '../workflow/placement'

/** Fixed node card width (px); used by the canvas when centering on drop. */
export const NODE_WIDTH = 200

/** Data carried on each workflow node, derived from the engine's Node.describe(). */
export interface NineShiftNodeData extends Record<string, unknown> {
  typeId: string
  category: string
  label: string
  description: string
  inputs: Record<string, PortSpecJson>
  outputs: Record<string, PortSpecJson>
  /** The node's JSON-Schema params contract, for the inspector form. */
  schema: Record<string, unknown>
  /** Current parameter values (seeded from schema defaults). */
  params: Record<string, unknown>
}

export type NineShiftNode = Node<NineShiftNodeData, 'nineshift'>

/** Graph state for the workflow canvas: nodes, edges, and edit operations. */
export function useWorkflow() {
  const [nodes, setNodes, onNodesChange] = useNodesState<NineShiftNode>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const idRef = useRef(0)

  const onConnect = useCallback(
    (connection: Connection) => setEdges((eds) => addEdge(connection, eds)),
    [setEdges],
  )

  const addNode = useCallback(
    (desc: NodeDescribe, position: XYPosition, bounds?: Bounds) => {
      const id = `${desc.type_id}_${++idRef.current}`
      const schema = desc.params_schema ?? {}
      const node: NineShiftNode = {
        id,
        type: 'nineshift',
        position,
        style: { width: NODE_WIDTH },
        selected: false,
        data: {
          typeId: desc.type_id,
          category: desc.category,
          label: desc.display_name,
          description: desc.description,
          inputs: desc.inputs,
          outputs: desc.outputs,
          schema,
          params: defaultsFromSchema(asSchema(schema)),
        },
      }
      // Never let a new card land on top of an existing one: the upper card
      // would cover its neighbour's port handles and silently swallow
      // drag-to-connect. Keep it inside the visible canvas too - a card nudged
      // under a side panel is unreachable, not merely untidy.
      setNodes((ns) => {
        const spot = avoidOverlap(
          position,
          ns.map((n) => n.position),
          bounds ? { bounds } : {},
        )
        return ns.concat({ ...node, position: spot })
      })
      return id
    },
    [setNodes],
  )

  // Tidy the whole graph into dependency-ordered columns, using the real
  // connections so nodes flow left to right by dependency rather than by
  // insertion order. Returns nothing; the caller decides whether to also
  // re-fit the viewport.
  const arrangeNodes = useCallback(
    (graphEdges: Edge[]) => {
      setNodes((ns) => {
        if (ns.length === 0) return ns
        const { positions } = autoLayout(
          ns.map((n) => ({
            id: n.id,
            // `measured` is populated by React Flow once a card has rendered;
            // fall back to the fixed width and a conservative height.
            width: n.measured?.width ?? NODE_WIDTH,
            height: n.measured?.height ?? 150,
          })),
          graphEdges.map((e) => ({ source: e.source, target: e.target })),
        )
        return ns.map((n) => {
          const spot = positions.get(n.id)
          return spot ? { ...n, position: spot } : n
        })
      })
    },
    [setNodes],
  )

  const selectNode = useCallback(
    (id: string | null) => {
      setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id })))
    },
    [setNodes],
  )

  // Update a single param on a node. `undefined` removes the key (e.g. an
  // emptied number field) so the engine's schema validation sees it as unset.
  const setNodeParam = useCallback(
    (id: string, key: string, value: unknown) => {
      setNodes((ns) =>
        ns.map((n) => {
          if (n.id !== id) return n
          const params = { ...n.data.params }
          if (value === undefined) delete params[key]
          else params[key] = value
          return { ...n, data: { ...n.data, params } }
        }),
      )
    },
    [setNodes],
  )

  // Merge several params at once (e.g. path + detected delimiter + X/Y fields).
  const setNodeParams = useCallback(
    (id: string, patch: Record<string, unknown>) => {
      setNodes((ns) =>
        ns.map((n) =>
          n.id === id ? { ...n, data: { ...n.data, params: { ...n.data.params, ...patch } } } : n,
        ),
      )
    },
    [setNodes],
  )

  // Replace the whole graph, used when opening a saved flow. Node ids come
  // from the file, so the counter is advanced past them to keep new ids unique.
  const loadGraph = useCallback(
    (loaded: NineShiftNode[], loadedEdges: Edge[]) => {
      setNodes(loaded)
      setEdges(loadedEdges)
      let max = 0
      for (const node of loaded) {
        const match = /_(\d+)$/.exec(node.id)
        if (match) max = Math.max(max, Number(match[1]))
      }
      idRef.current = Math.max(idRef.current, max)
    },
    [setNodes, setEdges],
  )

  const clearGraph = useCallback(() => {
    setNodes([])
    setEdges([])
    idRef.current = 0
  }, [setNodes, setEdges])

  // Remove one node and every edge attached to it.
  const deleteNode = useCallback(
    (id: string) => {
      setNodes((ns) => ns.filter((n) => n.id !== id))
      setEdges((es) => es.filter((e) => e.source !== id && e.target !== id))
    },
    [setNodes, setEdges],
  )

  return {
    nodes,
    edges,
    onNodesChange,
    onEdgesChange,
    onConnect,
    addNode,
    selectNode,
    setNodeParam,
    setNodeParams,
    arrangeNodes,
    loadGraph,
    clearGraph,
    deleteNode,
  }
}