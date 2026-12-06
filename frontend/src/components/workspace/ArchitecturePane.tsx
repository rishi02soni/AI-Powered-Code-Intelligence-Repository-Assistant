import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { ArrowUpRight, Box, Braces, Database, FileCode2, GitFork, Network, Route, Waypoints } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { workspaceApi, type Architecture, type SourceLocation } from '../../services/workspace'

type ArchitectureNode = Architecture['nodes'][number]
type DiagramNode = Node<{ item: ArchitectureNode; group: NodeGroup }, 'component'>
type NodeGroup = 'module' | 'api' | 'function' | 'class' | 'data' | 'other'

const kinds: Record<NodeGroup, { title: string; icon: typeof Box }> = {
  module: { title: 'Module', icon: Box },
  api: { title: 'API endpoint', icon: Route },
  function: { title: 'Function', icon: Braces },
  class: { title: 'Class', icon: Waypoints },
  data: { title: 'Data model', icon: Database },
  other: { title: 'Symbol', icon: FileCode2 },
}

function groupFor(kind: string): NodeGroup {
  const label = kind.toLowerCase()
  if (/route|endpoint|controller|request/.test(label)) return 'api'
  if (/database|table|model/.test(label)) return 'data'
  if (/class|interface|trait|enum|struct/.test(label)) return 'class'
  if (/function|method|procedure/.test(label)) return 'function'
  if (/file|module|package|config/.test(label)) return 'module'
  return 'other'
}

function ArchitectureCard({ data, selected }: NodeProps<DiagramNode>) {
  const type = kinds[data.group]
  const Icon = type.icon
  return (
    <div className="workspace-graph-node" data-kind={data.group} data-selected={selected || undefined}>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <button type="button" className="workspace-graph-node-content">
        <span className="workspace-graph-node-type"><Icon size={13} />{type.title}</span>
        <strong title={data.item.label}>{data.item.label}</strong>
        <small title={data.item.path}>{data.item.path.split('/').at(-1)}{data.item.start_line > 0 && ':' + data.item.start_line}</small>
      </button>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  )
}

const nodeTypes = { component: ArchitectureCard }

function arrangeGraph(data: Architecture, group: NodeGroup | 'all') {
  const available = group === 'all' ? [...data.nodes] : data.nodes.filter((item) => groupFor(item.kind) === group)
  const scopedIds = new Set(available.map((item) => item.id))
  if (group !== 'all') {
    const byId = new Map(data.nodes.map((item) => [item.id, item]))
    // Keep immediate neighbors visible so the filtered view retains relevant relationships.
    data.edges.forEach((item) => {
      const neighbor = byId.get(scopedIds.has(item.source) ? item.target : scopedIds.has(item.target) ? item.source : '')
      if (neighbor) available.push(neighbor)
    })
  }
  const components = [...new Map(available.map((item) => [item.id, item])).values()]
  const byGroup = new Map<NodeGroup, ArchitectureNode[]>()
  components.forEach((item) => {
    const nodeGroup = groupFor(item.kind)
    const nodes = byGroup.get(nodeGroup) ?? []
    nodes.push(item)
    byGroup.set(nodeGroup, nodes)
  })

  const nodes: DiagramNode[] = []
  let column = 0
  const orderedGroups: NodeGroup[] = ['module', 'api', 'class', 'function', 'data', 'other']
  for (const nodeGroup of orderedGroups) {
    const items = byGroup.get(nodeGroup)
    if (!items?.length) continue
    items.sort((a, b) => a.path.localeCompare(b.path) || a.start_line - b.start_line)
    items.forEach((item, index) => {
      nodes.push({
        id: item.id,
        type: 'component',
        position: { x: (column + Math.floor(index / 10)) * 242, y: (index % 10) * 112 },
        data: { item, group: nodeGroup },
        ariaLabel: `${kinds[nodeGroup].title} ${item.label}`,
      })
    })
    column += Math.ceil(items.length / 10)
  }

  const ids = new Set(nodes.map((item) => item.id))
  const edges: Edge[] = data.edges
    .filter((item) => ids.has(item.source) && ids.has(item.target))
    .map((item) => ({
      id: item.id,
      source: item.source,
      target: item.target,
      type: 'smoothstep',
      ariaLabel: item.kind,
      markerEnd: { type: MarkerType.ArrowClosed, color: '#606c76', width: 15, height: 15 },
      style: { stroke: '#606c76', strokeWidth: 1.5 },
      interactionWidth: 12,
    }))
  return { nodes, edges }
}

export default function ArchitecturePane({
  repositoryId,
  commitSha,
  onNavigate,
}: {
  repositoryId: string
  commitSha?: string
  onNavigate: (source: SourceLocation) => void
}) {
  const [data, setData] = useState<Architecture>()
  const [error, setError] = useState('')
  const [kind, setKind] = useState<NodeGroup | 'all'>('all')
  const [selected, setSelected] = useState<string>()
  const graph = useMemo(() => data ? arrangeGraph(data, kind) : { nodes: [], edges: [] }, [data, kind])
  const selectedNode = graph.nodes.find((item) => item.id === selected)?.data.item

  useEffect(() => {
    setData(undefined)
    setError('')
    setSelected(undefined)
    setKind('all')
    if (!commitSha) return
    const controller = new AbortController()
    workspaceApi.architecture(repositoryId, commitSha, controller.signal).then(setData).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [repositoryId, commitSha])

  function openSource(item: ArchitectureNode) {
    onNavigate({ path: item.path, start_line: Math.max(1, item.start_line), commit_sha: data?.commit_sha ?? undefined })
  }

  return (
    <section className="workspace-architecture" aria-label="Architecture visualization">
      <div className="workspace-architecture-header">
        <div><Network size={18} /><div><h2>Architecture</h2><p>Indexed modules, symbols, and relationships</p></div></div>
        {data && data.nodes.length > 0 && <div className="workspace-architecture-controls">
          <label><span className="workspace-visually-hidden">Filter architecture by symbol type</span>
            <select value={kind} onChange={(event) => setKind(event.target.value as NodeGroup | 'all')}>
              <option value="all">All nodes</option>
              {[...new Set(data.nodes.map((item) => groupFor(item.kind)))].map((group) =>
                <option value={group} key={group}>{kinds[group].title}</option>)}
            </select>
          </label>
          <span>{graph.nodes.length} nodes · {graph.edges.length} edges</span>
          {data.truncated && <span title="The architecture API limits the number of modules, symbols, and relationships drawn.">Partial graph</span>}
        </div>}
      </div>
      <div className="workspace-graph">
        {error ? <div className="workspace-empty" role="alert"><Network size={26} /><p>{error}</p></div>
          : !commitSha ? <div className="workspace-empty"><Network size={29} /><h3>Repository architecture</h3><p>Index this repository to build its dependency graph.</p></div>
          : !data ? <div className="workspace-empty"><span className="workspace-spinner" /><p>Loading architecture…</p></div>
          : graph.nodes.length === 0 ? <div className="workspace-empty"><Network size={29} /><p>No graph nodes for this snapshot.</p></div>
          : <ReactFlow
              key={`${data.commit_sha}:${kind}`}
              nodes={graph.nodes.map((node) => ({ ...node, selected: node.id === selected }))}
              edges={graph.edges}
              nodeTypes={nodeTypes}
              onNodeClick={(_event, node) => setSelected(node.id)}
              onNodeDoubleClick={(_event, node) => openSource(node.data.item)}
              onPaneClick={() => setSelected(undefined)}
              nodesDraggable={false}
              nodesConnectable={false}
              edgesFocusable={false}
              minZoom={0.12}
              maxZoom={1.6}
              fitView
              fitViewOptions={{ padding: 0.18, maxZoom: 1.05 }}
              colorMode="dark"
              proOptions={{ hideAttribution: true }}
              aria-label="Repository dependency graph"
            >
              <Background color="#31343a" gap={22} />
              <Controls showInteractive={false} />
            </ReactFlow>}
      </div>
      {selectedNode && <div className="workspace-architecture-selection">
        <GitFork size={15} />
        <div><strong>{selectedNode.label}</strong><small>{selectedNode.path}:{selectedNode.start_line}</small></div>
        <button type="button" onClick={() => openSource(selectedNode)}>Open source <ArrowUpRight size={14} /></button>
      </div>}
    </section>
  )
}
