use crate::sexp::Pad;
use crate::spec::Spec;
use crate::step::StepModel;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
pub enum Status { Pass, Info, Warn, Fail }
impl Status {
    pub fn label(&self) -> &'static str {
        match self { Status::Pass => "PASS", Status::Info => "INFO", Status::Warn => "WARN", Status::Fail => "FAIL" }
    }
}

pub struct Row { pub status: Status, pub item: String, pub expected: String, pub actual: String }

pub struct Feet {
    /// index of the axis the leads run along (0 = x, 1 = y); for quads always 0
    pub q_axis: usize,
    pub pins: usize,
    pub pitch: f64,
    pub width: f64,
    pub span: f64,
    pub foot_len: f64,
    pub centre: [f64; 2],
    pub zmin: f64,
}

fn bins(vals: &[(f64, f64)], pitch: f64, b_min: f64, b_max: f64, b_nom: f64, expect: usize) -> Vec<(f64, f64, f64, f64)> {
    // (p, q) feet vertices -> per-pin (centre_p, width_p, q_min_abs, q_max_abs); p is relative to the package centre.
    // Pins sit on a pitch grid centred on the package, with slot centres at k*pitch or (k+0.5)*pitch.
    if vals.is_empty() { return vec![]; }
    // Slot centres sit at k*pitch or (k+0.5)*pitch about the package centre. Foot vertices are mostly foot *edges*,
    // so pick the grid offset whose bins have widths closest to the expected foot width.
    let group = |off: f64| -> std::collections::BTreeMap<i64, Vec<(f64, f64)>> {
        let mut m: std::collections::BTreeMap<i64, Vec<(f64, f64)>> = Default::default();
        for &(p, q) in vals { m.entry((p / pitch - off).round() as i64).or_default().push((p, q)); }
        m
    };
    let keep = |m: &std::collections::BTreeMap<i64, Vec<(f64, f64)>>| -> usize { (m.values().map(|v| v.len()).max().unwrap_or(0) as f64 * 0.4).ceil().max(3.0) as usize };
    let cost = |m: &std::collections::BTreeMap<i64, Vec<(f64, f64)>>| -> f64 {
        let kp = keep(m);
        let n = m.values().filter(|v| v.len() >= kp).count();
        (n as f64 - expect as f64).abs() * 10.0 + m.values().filter(|v| v.len() >= kp).map(|v| {
            let w = v.iter().map(|x| x.0).fold(f64::MIN, f64::max) - v.iter().map(|x| x.0).fold(f64::MAX, f64::min);
            (w - b_nom).abs()
        }).sum::<f64>()
    };
    let (m0, m5) = (group(0.0), group(0.5));
    let m = if cost(&m0) <= cost(&m5) { m0 } else { m5 };
    let kp = keep(&m);
    m.values().filter(|v| v.len() >= kp).filter_map(|v| {
        let pl = v.iter().map(|x| x.0).fold(f64::MAX, f64::min);
        let ph = v.iter().map(|x| x.0).fold(f64::MIN, f64::max);
        if ph - pl < 0.5 * b_min || ph - pl > 2.0 * b_max { return None; }
        let qa = v.iter().map(|x| x.1.abs()).fold(f64::MAX, f64::min);
        let qb = v.iter().map(|x| x.1.abs()).fold(f64::MIN, f64::max);
        Some(((pl + ph) / 2.0, ph - pl, qa, qb))
    }).collect()
}

pub fn analyse(m: &StepModel, s: &Spec) -> Feet {
    let (lo, hi) = m.bbox();
    let body_half = if s.kind == "gullwing_quad" { s.body_d[0] / 2.0 } else { s.body_e1[0] / 2.0 } - 0.1;
    let near = |v: &[f64; 3]| v[2] <= lo[2] + 0.10;
    let bc = [(lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0];
    let feet_all: Vec<[f64; 3]> = m.vertices.iter().copied().filter(|v| near(v)).collect();
    let centre = bc;
    let b_min = s.lead_b[0];
    let mut best: Option<(f64, Feet)> = None;
    let quad = s.kind == "gullwing_quad";
    let per_side = if quad { s.pins / 4 } else { s.pins / 2 };
    let axes: &[usize] = if quad { &[0] } else { &[0, 1] };
    for &q in axes {
        let p = 1 - q;
        let feet: Vec<[f64; 3]> = feet_all.iter().copied().filter(|v| if quad { (v[0] - bc[0]).abs().max((v[1] - bc[1]).abs()) >= body_half } else { (v[q] - bc[q]).abs() >= body_half }).collect();
        let mut pins: Vec<(f64, f64, f64, f64)> = vec![];
        if quad {
            // four sides: classify by dominant offset from centre
            let mut sides: [Vec<(f64, f64)>; 4] = Default::default();
            for v in &feet {
                let (dx, dy) = (v[0] - centre[0], v[1] - centre[1]);
                if dx.abs() > dy.abs() { sides[if dx < 0.0 { 0 } else { 1 }].push((v[1] - centre[1], dx)); }
                else { sides[if dy < 0.0 { 2 } else { 3 }].push((v[0] - centre[0], dy)); }
            }
            for sd in &sides { pins.extend(bins(sd, s.pitch, b_min, s.lead_b[1], (s.lead_b[0] + s.lead_b[1]) / 2.0, per_side)); }
        } else {
            let mut sides: [Vec<(f64, f64)>; 2] = Default::default();
            for v in &feet {
                let dq = v[q] - centre[q];
                sides[if dq < 0.0 { 0 } else { 1 }].push((v[p] - centre[p], dq));
            }
            for sd in &sides { pins.extend(bins(sd, s.pitch, b_min, s.lead_b[1], (s.lead_b[0] + s.lead_b[1]) / 2.0, per_side)); }
        }
        if std::env::var("FPGEN_DEBUG").is_ok() { eprintln!("{} q={} pins(p,w,qin,qout)={:?}", s.name, q, pins); }
        let n = pins.len();
        let mut diffs: Vec<f64> = vec![];
        // pitch: smallest positive centre difference among pins sharing a side is approximated by global min diff
        let mut cs: Vec<f64> = pins.iter().map(|x| x.0).collect();
        cs.sort_by(|a, b| a.partial_cmp(b).unwrap());
        for w in cs.windows(2) { let d = w[1] - w[0]; if d > 0.05 { diffs.push(d); } }
        let pitch = diffs.iter().copied().fold(f64::MAX, f64::min);
        let pitch = if pitch == f64::MAX { 0.0 } else { pitch };
        let width = if n > 0 { pins.iter().map(|x| x.1).sum::<f64>() / n as f64 } else { 0.0 };
        let foot_len = if n > 0 { pins.iter().map(|x| x.3 - x.2).sum::<f64>() / n as f64 } else { 0.0 };
        let span = if quad { hi[0] - lo[0] } else { hi[q] - lo[q] };
        let score = (n as f64 - s.pins as f64).abs() * 10.0 + (pitch - s.pitch).abs();
        let f = Feet { q_axis: q, pins: n, pitch, width, span, foot_len, centre, zmin: lo[2] };
        if best.as_ref().map_or(true, |b| score < b.0) { best = Some((score, f)); }
    }
    best.unwrap().1
}

fn range(item: &str, v: f64, r: [f64; 2], tol_ok: f64, tol_warn: f64, unit: &str) -> Row {
    let d = if v < r[0] { r[0] - v } else if v > r[1] { v - r[1] } else { 0.0 };
    let st = if d <= tol_ok { Status::Pass } else if d <= tol_warn { Status::Warn } else { Status::Fail };
    Row { status: st, item: item.into(), expected: format!("{:.2}..{:.2} {unit}", r[0], r[1]), actual: format!("{:.3} {unit}", v) }
}

pub fn step_vs_datasheet(m: &StepModel, s: &Spec, f: &Feet) -> Vec<Row> {
    let mut rows = vec![];
    let (lo, hi) = m.bbox();
    if m.transforms > 0 || m.solids > 80 {
        rows.push(Row { status: Status::Info, item: "STEP structure".into(), expected: "single placement".into(), actual: format!("{} solids, {} transforms: vertex bbox ignores assembly transforms", m.solids, m.transforms) });
    }
    let quad = s.kind == "gullwing_quad";
    let (d_act, e_act) = if quad { (hi[0] - lo[0], hi[1] - lo[1]) } else { (hi[1 - f.q_axis] - lo[1 - f.q_axis], hi[f.q_axis] - lo[f.q_axis]) };
    if quad {
        rows.push(range("STEP extent X (lead span D)", d_act, s.span, 0.05, 0.15, "mm"));
    } else {
        rows.push(range("STEP extent along pin rows (body D)", d_act, s.body_d, 0.05, 0.15, "mm"));
    }
    rows.push(range("STEP extent across rows (lead span E)", e_act, s.span, 0.05, 0.15, "mm"));
    let h = hi[2] - lo[2];
    rows.push(Row { status: if h <= s.height_max + 0.02 { Status::Pass } else if h <= s.height_max + 0.1 { Status::Warn } else { Status::Fail }, item: "STEP height".into(), expected: format!("<= {:.2} mm", s.height_max), actual: format!("{:.3} mm", h) });
    rows.push(Row { status: if f.pins == s.pins { Status::Pass } else { Status::Fail }, item: "lead feet found in STEP".into(), expected: s.pins.to_string(), actual: f.pins.to_string() });
    rows.push(range("lead pitch in STEP", f.pitch, [s.pitch, s.pitch], 0.02, 0.05, "mm"));
    rows.push(range("lead foot width in STEP", f.width, s.lead_b, 0.03, 0.08, "mm"));
    let mut fl = range("lead foot length in STEP (flat part of foot only)", f.foot_len, s.lead_l, 0.05, 0.15, "mm");
    fl.status = fl.status.min(Status::Warn);
    rows.push(fl);
    rows
}

pub struct PadStats { pub count: usize, pub pitch: f64, pub len: f64, pub w: f64, pub span: f64 }

pub fn pad_stats(p: &[Pad]) -> PadStats {
    let median = |mut v: Vec<f64>| { v.sort_by(|a, b| a.partial_cmp(b).unwrap()); if v.is_empty() { 0.0 } else { v[v.len() / 2] } };
    let len = median(p.iter().map(|a| a.w.max(a.h)).collect());
    let w = median(p.iter().map(|a| a.w.min(a.h)).collect());
    let xl = p.iter().map(|a| a.x - a.w / 2.0).fold(f64::MAX, f64::min);
    let xh = p.iter().map(|a| a.x + a.w / 2.0).fold(f64::MIN, f64::max);
    let mut ys: Vec<f64> = p.iter().map(|a| a.y).collect();
    ys.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let mut pitch = f64::MAX;
    for k in ys.windows(2) { let d = k[1] - k[0]; if d > 0.05 && d < pitch { pitch = d; } }
    PadStats { count: p.len(), pitch: if pitch == f64::MAX { 0.0 } else { pitch }, len, w, span: xh - xl }
}

fn cmp(item: &str, a: f64, b: f64, warn: f64, fail: f64, status_cap: Status, unit: &str) -> Row {
    let d = (a - b).abs();
    let st = if d <= warn { Status::Pass } else if d <= fail { Status::Warn } else { Status::Fail };
    Row { status: st.min(status_cap), item: item.into(), expected: format!("{:.3} {unit}", b), actual: format!("{:.3} {unit}", a) }
}

/// generated footprint vs. the datasheet's own recommended land pattern
pub fn gen_vs_ref(s: &Spec, gen: &[Pad], c_span_gen: f64) -> Vec<Row> {
    let Some(r) = &s.ref_land else { return vec![] };
    let g = pad_stats(gen);
    vec![
        cmp(&format!("raw IPC pad length vs {}", r.source), g.len, r.pad_len, 0.15, 0.30, Status::Warn, "mm"),
        cmp("IPC pad width vs datasheet land", g.w, r.pad_w, 0.10, 0.20, Status::Warn, "mm"),
        cmp("IPC pad centre span vs datasheet land", c_span_gen, r.center_span, 0.15, 0.30, Status::Warn, "mm"),
    ]
}

/// footprint currently in the design vs. the generated one (informational; never fails the run)
pub fn gen_vs_existing(gen: &[Pad], old: &[Pad]) -> Vec<Row> {
    let (g, o) = (pad_stats(gen), pad_stats(old));
    let mut rows = vec![Row { status: if g.count == o.count { Status::Pass } else { Status::Warn }, item: "existing footprint: pad count".into(), expected: g.count.to_string(), actual: o.count.to_string() }];
    rows.push(cmp("existing footprint: pitch", o.pitch, g.pitch, 0.02, 0.05, Status::Warn, "mm"));
    rows.push(cmp("existing footprint: pad length", o.len, g.len, 0.15, 0.35, Status::Warn, "mm"));
    rows.push(cmp("existing footprint: pad width", o.w, g.w, 0.10, 0.25, Status::Warn, "mm"));
    rows.push(cmp("existing footprint: outer span", o.span, g.span, 0.20, 0.50, Status::Warn, "mm"));
    rows
}
