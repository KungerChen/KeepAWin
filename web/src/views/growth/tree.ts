import { openPath, r1, rng, type Pt } from './model'

/** 树在 520×440 的画布里生成；所有随机性来自 seed，同样的数据每次画出同一棵树 */
export const TREE_W = 520
export const TREE_H = 440

export interface BranchIn {
  key: string
  count: number
  fruits: string[]
}
export interface Leaf {
  x: number
  y: number
  a: number
  len: number
  wid: number
  tone: number
  delay: number
}
export interface Fruit {
  day: string
  x: number
  y: number
  sx: number
  sy: number
  delay: number
}
export interface Branch {
  key: string
  d: string
  w: number
  twigs: string[]
  leaves: Leaf[]
  fruits: Fruit[]
  tip: Pt
  more: number
  delay: number
}
export interface Tree {
  stage: number
  cx: number
  baseY: number
  trunk: string
  bark: string[]
  roots: string[]
  ground: string
  grass: string
  branches: Branch[]
  crown: Leaf[]
  top: Pt
}

const HEIGHT = [0, 0.17, 0.27, 0.44, 0.57, 0.67, 0.75]
const GIRTH = [0, 2.4, 3.4, 8, 12, 16, 20]
const LEAF_CAP = [0, 4, 8, 16, 28, 40, 54]
const LEAF_LEN = [0, 10, 11, 12.5, 13, 13.5, 14]

const add = (a: Pt, b: Pt, k = 1): Pt => [a[0] + b[0] * k, a[1] + b[1] * k]
const frac = (x: number) => x - Math.floor(x)
const deg = (rad: number) => r1((rad * 180) / Math.PI)

export function growTree(stage: number, input: BranchIn[], seed: number, opts: { cap?: number[]; leafScale?: number } = {}): Tree {
  const rand = rng(seed)
  const s = Math.max(0, Math.min(6, Math.round(stage)))
  const cap = opts.cap ?? LEAF_CAP
  const leafScale = opts.leafScale ?? 1
  const cx = TREE_W / 2
  const by = TREE_H - 34
  const Th = (TREE_H - 70) * HEIGHT[s]
  const T = GIRTH[s]

  const P0: Pt = [cx, by]
  const P1: Pt = [cx + (rand() - 0.5) * 22, by - Th * 0.35]
  const P2: Pt = [cx + (rand() - 0.5) * 28, by - Th * 0.7]
  const P3: Pt = [cx + (rand() - 0.5) * 14, by - Th]
  const bez = (t: number): Pt => {
    const u = 1 - t
    return [
      u * u * u * P0[0] + 3 * u * u * t * P1[0] + 3 * u * t * t * P2[0] + t * t * t * P3[0],
      u * u * u * P0[1] + 3 * u * u * t * P1[1] + 3 * u * t * t * P2[1] + t * t * t * P3[1],
    ]
  }
  const nrm = (t: number): Pt => {
    const u = 1 - t
    const dx = 3 * u * u * (P1[0] - P0[0]) + 6 * u * t * (P2[0] - P1[0]) + 3 * t * t * (P3[0] - P2[0])
    const dy = 3 * u * u * (P1[1] - P0[1]) + 6 * u * t * (P2[1] - P1[1]) + 3 * t * t * (P3[1] - P2[1])
    const l = Math.hypot(dx, dy) || 1
    return [-dy / l, dx / l]
  }
  const girth = (t: number) => T * (1 - 0.72 * t) + (t < 0.12 ? T * 0.7 * (1 - t / 0.12) ** 2 : 0)

  /* 树干：沿中心线两侧偏移成封闭外形 */
  let trunk = ''
  const bark: string[] = []
  const roots: string[] = []
  if (s > 0) {
    const L: Pt[] = []
    const R: Pt[] = []
    for (let i = 0; i <= 12; i++) {
      const t = i / 12
      const c = bez(t)
      const n = nrm(t)
      const h = girth(t) / 2
      L.push(add(c, n, h))
      R.push(add(c, n, -h))
    }
    trunk = openPath(L) + openPath(R.reverse()).replace(/^M/, 'L') + 'Z'
    if (s >= 3) {
      for (let j = 0; j < 4; j++) {
        const o = -0.62 + j * 0.4 + (rand() - 0.5) * 0.12
        const t0 = 0.05 + rand() * 0.12
        const t1 = 0.4 + rand() * 0.35
        const pts: Pt[] = []
        for (let i = 0; i <= 5; i++) {
          const t = t0 + ((t1 - t0) * i) / 5
          pts.push(add(bez(t), nrm(t), (girth(t) / 2) * o + (rand() - 0.5) * 0.8))
        }
        bark.push(openPath(pts))
      }
      for (const side of [-1, 1, -1]) {
        const k = roots.length
        const reach = T + 18 + rand() * 18 - k * 6
        roots.push(
          openPath([
            [cx + side * T * 0.3, by - 2],
            [cx + side * (T * 0.8 + 8), by + 2 + k],
            [cx + side * reach, by + 5 + k * 2],
          ]),
        )
      }
    }
  }

  /* 地面与草痕 */
  const gpts: Pt[] = []
  for (let x = cx - 210; x <= cx + 210; x += 35) gpts.push([x, by + (rand() - 0.5) * 2.4])
  const ground = openPath(gpts)
  let grass = ''
  for (let i = 0; i < 9; i++) {
    const x = cx + (rand() - 0.5) * 300
    if (Math.abs(x - cx) < T + 10) continue
    const hgt = 4 + rand() * 5
    grass += `M${r1(x)} ${r1(by)}q${r1(-1 - rand() * 2)} ${r1(-hgt * 0.6)} ${r1(-2 - rand() * 2)} ${r1(-hgt)}`
    grass += `M${r1(x + 2)} ${r1(by)}q${r1(1 + rand())} ${r1(-hgt * 0.5)} ${r1(2.5)} ${r1(-hgt * 0.8)}`
  }

  /* 枝：分类越多条越长、越靠下 */
  const sorted = [...input].filter((b) => b.count > 0).sort((a, b) => b.count - a.count)
  const n = sorted.length
  const maxC = Math.max(1, ...sorted.map((b) => b.count))
  const flip = seed % 2 ? 1 : -1
  const branches: Branch[] = []
  sorted.forEach((b, k) => {
    const hf = n === 1 ? 0.6 : k / (n - 1)
    const tA = s <= 2 ? 0.45 + 0.5 * hf : 0.42 + 0.52 * hf
    const side = (k % 2 ? 1 : -1) * flip
    const wgt = Math.sqrt(b.count / maxC)
    const ang = ((64 - 36 * hf + (rand() - 0.5) * 10) * Math.PI) / 180
    const Lb = s <= 2 ? 16 + 14 * wgt : Th * (s >= 5 ? 0.62 : 0.52) * (0.55 + 0.45 * wgt) * (1 - 0.35 * hf) + 10
    const S = bez(tA)
    const dir: Pt = [side * Math.sin(ang), -Math.cos(ang)]
    const E: Pt = [S[0] + dir[0] * Lb, S[1] + dir[1] * Lb - Lb * 0.08]
    const C: Pt = [S[0] + dir[0] * Lb * 0.5, S[1] + dir[1] * Lb * 0.5 - Lb * 0.16]
    const qs = (p0: Pt, c: Pt, e: Pt) => ({
      at: (u: number): Pt => [
        (1 - u) ** 2 * p0[0] + 2 * (1 - u) * u * c[0] + u * u * e[0],
        (1 - u) ** 2 * p0[1] + 2 * (1 - u) * u * c[1] + u * u * e[1],
      ],
      ang: (u: number) => Math.atan2(2 * (1 - u) * (c[1] - p0[1]) + 2 * u * (e[1] - c[1]), 2 * (1 - u) * (c[0] - p0[0]) + 2 * u * (e[0] - c[0])),
    })
    const main = qs(S, C, E)
    const holders = [main]
    const twigs: string[] = []
    const twigN = s >= 3 ? (b.count > 14 ? (s >= 5 ? 3 : 2) : b.count > 4 ? 1 : 0) : 0
    for (let j = 0; j < twigN; j++) {
      const u = [0.52, 0.74, 0.36][j]
      const P = main.at(u)
      const th = main.ang(u)
      const a1 = th + 0.62
      const a2 = th - 0.62
      const up = Math.sin(a1) < Math.sin(a2) ? a1 : a2
      const ta = j === 1 ? (up === a1 ? a2 : a1) * 0.3 + up * 0.7 : up
      const lt = Lb * (0.3 + rand() * 0.1)
      const Et: Pt = [P[0] + Math.cos(ta) * lt, P[1] + Math.sin(ta) * lt]
      const Ct: Pt = [(P[0] + Et[0]) / 2, (P[1] + Et[1]) / 2 - lt * 0.12]
      twigs.push(`M${r1(P[0])} ${r1(P[1])}Q${r1(Ct[0])} ${r1(Ct[1])} ${r1(Et[0])} ${r1(Et[1])}`)
      holders.push(qs(P, Ct, Et))
    }
    const delay = 0.3 + k * 0.14
    const shown = Math.min(b.count, cap[s])
    const leaves: Leaf[] = []
    for (let j = 0; j < shown; j++) {
      const h = holders[j % (holders.length + 1)] ?? main
      const u = j === 0 ? 1 : 0.28 + 0.72 * frac((j + 1) * 0.618 + rand() * 0.08)
      const [x, y] = h.at(u)
      const th = h.ang(u)
      const a = j === 0 ? th : th + (j % 2 ? 1 : -1) * (0.75 + rand() * 0.45)
      const len = LEAF_LEN[s] * (0.8 + rand() * 0.4) * leafScale
      const r = rand()
      leaves.push({ x: r1(x), y: r1(y), a: deg(a), len, wid: len * 0.36, tone: r < 0.1 ? 2 : r < 0.36 ? 1 : 0, delay: delay + 0.45 + Math.min(1.1, j * 0.03) })
    }
    const fruits: Fruit[] = b.fruits.slice(0, 8).map((day, i) => {
      const [x, y] = main.at(0.36 + 0.56 * rand())
      const fx = x + (rand() - 0.5) * 5
      return { day, sx: r1(x), sy: r1(y), x: r1(fx), y: r1(y + 10 + rand() * 4), delay: delay + 1.5 + i * 0.09 }
    })
    branches.push({
      key: b.key,
      d: `M${r1(S[0])} ${r1(S[1])}Q${r1(C[0])} ${r1(C[1])} ${r1(E[0])} ${r1(E[1])}`,
      w: r1(s <= 2 ? 1.3 : Math.max(1.4, T * 0.42 * (0.55 + 0.45 * wgt) * (1 - 0.3 * hf))),
      twigs,
      leaves,
      fruits,
      tip: [r1(E[0]), r1(E[1])],
      more: b.count - shown,
      delay,
    })
  })

  /* 顶芽 / 子叶：阶段本身的形态，不代表任何记录 */
  const top = bez(1)
  const crown: Leaf[] = []
  if (s === 1) {
    crown.push({ x: r1(top[0]), y: r1(top[1]), a: -152, len: 17, wid: 7.5, tone: 1, delay: 0.5 })
    crown.push({ x: r1(top[0]), y: r1(top[1]), a: -28, len: 17, wid: 7.5, tone: 1, delay: 0.58 })
  } else if (s >= 2) {
    const L = 8 + s
    crown.push({ x: r1(top[0]), y: r1(top[1]), a: -112, len: L, wid: L * 0.34, tone: 1, delay: 0.4 })
    crown.push({ x: r1(top[0]), y: r1(top[1]), a: -70, len: L * 0.9, wid: L * 0.32, tone: 1, delay: 0.46 })
  }

  return { stage: s, cx, baseY: by, trunk, bark, roots, ground, grass, branches, crown, top: [r1(top[0]), r1(top[1])] }
}
