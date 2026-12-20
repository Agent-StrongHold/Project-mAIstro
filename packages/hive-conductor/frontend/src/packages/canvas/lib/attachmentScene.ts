// Fixed-page editor adapter for Canvas' named sockets and parent-local translations.
export type Socket = { name: string; x: number; y: number };
export type Layer = {
  id: string; name: string; text: string; x: number; y: number; width: number; height: number;
  color: string; background: string; sockets?: Socket[]; parent_id?: string; parent_socket?: string;
};

export function position(layers: Layer[], layer: Layer) {
  let x = layer.x, y = layer.y;
  const seen = new Set([layer.id]);
  let current = layer;
  while (current.parent_id) {
    const parent = layers.find(l => l.id === current.parent_id);
    if (!parent || seen.has(parent.id)) throw new Error('Missing parent or circular attachment');
    const socket = parent.sockets?.find(s => s.name === current.parent_socket);
    if (!socket) throw new Error('Missing connection point');
    seen.add(parent.id);
    x += parent.x + socket.x;
    y += parent.y + socket.y;
    current = parent;
  }
  return { x, y };
}

export function attach(layers: Layer[], child: Layer, parent_id: string, parent_socket: string) {
  const next = layers.map(l => l.id === child.id ? { ...l, parent_id, parent_socket, x: 0, y: 0 } : l);
  position(next, next.find(l => l.id === child.id)!); // Reject cycles before replacing editor state.
  return next;
}

export function detach(layers: Layer[], child: Layer): Layer {
  return { ...child, ...position(layers, child), parent_id: undefined, parent_socket: undefined };
}

// Import only editor data. In particular colors flow into downloadable HTML style attributes.
export function openScene(text: string): Layer[] {
  const { version, layers } = JSON.parse(text);
  if (version !== 1 || !Array.isArray(layers) || !layers.length || layers.length > 512) throw new Error('Invalid scene');
  const ids = new Set<string>();
  for (const l of layers) {
    if (!l || typeof l.id !== 'string' || !l.id || ids.has(l.id) || typeof l.name !== 'string' || typeof l.text !== 'string' ||
      ![l.x,l.y,l.width,l.height].every(Number.isFinite) || l.width <= 0 || l.height <= 0 ||
      ![l.color,l.background].every(c => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c)) ||
      (l.sockets !== undefined && (!Array.isArray(l.sockets) || l.sockets.some((s: Socket) => !s || typeof s.name !== 'string' || !s.name.trim() || !Number.isFinite(s.x) || !Number.isFinite(s.y)) || new Set(l.sockets.map((s: Socket) => s.name)).size !== l.sockets.length)) ||
      ((l.parent_id !== undefined || l.parent_socket !== undefined) && !(typeof l.parent_id === 'string' && l.parent_id && typeof l.parent_socket === 'string' && l.parent_socket))) throw new Error('Invalid layer');
    ids.add(l.id);
  }
  for (const layer of layers) position(layers, layer);
  return layers;
}
