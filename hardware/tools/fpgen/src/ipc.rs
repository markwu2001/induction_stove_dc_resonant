//! IPC-7351B gull-wing land pattern (Z/G/X) calculation.
//! Goal tables are the values I know for gull-wing leads (toe / heel / side, mm) and the courtyard excess;
//! IPC-7351 itself is paywalled, so verify them against your copy before relying on the output.
use crate::spec::Spec;

pub struct Land {
    pub pad_len: f64,
    pub pad_w: f64,
    /// pad-centre to pad-centre distance across the package
    pub center_span: f64,
    pub z_outer: f64,
    pub g_inner: f64,
    pub courtyard_excess: f64,
}

const F: f64 = 0.10; // fabrication tolerance
const P: f64 = 0.05; // placement tolerance
const MIN_PAD_GAP: f64 = 0.20;

pub fn gullwing(s: &Spec) -> Land {
    let (jt, jh, js, cy) = match s.density() {
        'M' => (0.55, 0.45, 0.05, 0.50),
        'L' => (0.15, 0.25, 0.01, 0.10),
        _ => (0.35, 0.35, 0.03, 0.25),
    };
    let (lmin, lmax) = (s.span[0], s.span[1]);
    let (tmin, tmax) = (s.lead_l[0], s.lead_l[1]);
    let (wmin, wmax) = (s.lead_b[0], s.lead_b[1]);
    let smin = lmin - 2.0 * tmax;
    let smax = lmax - 2.0 * tmin;
    let cl = lmax - lmin;
    let cs = smax - smin;
    let cw = wmax - wmin;
    let r = |v: f64| (v * 100.0).round() / 100.0;
    let z = r(lmin + 2.0 * jt + (cl * cl + F * F + P * P).sqrt());
    let g = r(smax - 2.0 * jh - (cs * cs + F * F + P * P).sqrt());
    let mut x = r(wmax + 2.0 * js + (cw * cw + F * F + P * P).sqrt());
    if s.pitch - x < MIN_PAD_GAP {
        x = r(s.pitch - MIN_PAD_GAP);
    }
    Land { pad_len: r((z - g) / 2.0), pad_w: x, center_span: r((z + g) / 2.0), z_outer: z, g_inner: g, courtyard_excess: cy }
}

/// Land actually written to the footprint: the datasheet's own recommended land when the spec has one
/// (and `ipc_only` is false), otherwise the IPC-7351B result.
pub fn chosen(s: &Spec, ipc: &Land, ipc_only: bool) -> (Land, &'static str) {
    match (&s.ref_land, ipc_only) {
        (Some(r), false) => (Land { pad_len: r.pad_len, pad_w: r.pad_w, center_span: r.center_span, z_outer: r.center_span + r.pad_len, g_inner: r.center_span - r.pad_len, courtyard_excess: ipc.courtyard_excess }, "datasheet recommended land"),
        _ => (Land { pad_len: ipc.pad_len, pad_w: ipc.pad_w, center_span: ipc.center_span, z_outer: ipc.z_outer, g_inner: ipc.g_inner, courtyard_excess: ipc.courtyard_excess }, "IPC-7351B"),
    }
}
