use crate::ipc::Land;
use crate::sexp::Pad;
use crate::spec::Spec;
use std::fmt::Write;

fn slots(s: &Spec) -> (Vec<usize>, Vec<usize>, usize) {
    let half = s.pins / 2;
    let l = s.left_slots.clone().unwrap_or_else(|| (0..half).collect());
    let r = s.right_slots.clone().unwrap_or_else(|| (0..half).collect());
    let n = l.iter().chain(r.iter()).max().map(|m| m + 1).unwrap_or(half);
    (l, r, n)
}

/// Pads in KiCad convention: pin 1 top-left, counter-clockwise; y points down.
pub fn pads(s: &Spec, land: &Land) -> Vec<Pad> {
    let mut v = vec![];
    let mk = |n: usize, x: f64, y: f64, w: f64, h: f64| Pad { number: n.to_string(), x, y, w, h };
    match s.kind.as_str() {
        "gullwing_quad" => {
            let per = s.pins / 4;
            let c = land.center_span / 2.0;
            let y0 = |i: usize| (i as f64 - (per as f64 - 1.0) / 2.0) * s.pitch;
            let mut n = 1;
            for i in 0..per { v.push(mk(n, -c, y0(i), land.pad_len, land.pad_w)); n += 1; } // left, down
            for i in 0..per { v.push(mk(n, y0(i), c, land.pad_w, land.pad_len)); n += 1; } // bottom, L->R
            for i in (0..per).rev() { v.push(mk(n, c, y0(i), land.pad_len, land.pad_w)); n += 1; } // right, up
            for i in (0..per).rev() { v.push(mk(n, y0(i), -c, land.pad_w, land.pad_len)); n += 1; } // top, R->L
        }
        _ => {
            let (l, r, ns) = slots(s);
            let c = land.center_span / 2.0;
            let y = |slot: usize| (slot as f64 - (ns as f64 - 1.0) / 2.0) * s.pitch;
            let mut n = 1;
            for &sl in &l { v.push(mk(n, -c, y(sl), land.pad_len, land.pad_w)); n += 1; }
            for &sl in r.iter().rev() { v.push(mk(n, c, y(sl), land.pad_len, land.pad_w)); n += 1; }
        }
    }
    v
}

fn r2(v: f64) -> f64 { (v * 100.0).round() / 100.0 }
fn up05(v: f64) -> f64 { (v / 0.05).ceil() * 0.05 }

pub fn write(s: &Spec, land: &Land, pads: &[Pad], model: Option<(&str, [f64; 3])>) -> String {
    let mid = |r: [f64; 2]| (r[0] + r[1]) / 2.0;
    let quad = s.kind == "gullwing_quad";
    let (bx, by) = if quad { (mid(s.body_d), mid(s.body_d)) } else { (mid(s.body_e1), mid(s.body_d)) };
    let (mut xe, mut ye) = (bx / 2.0, by / 2.0);
    for p in pads {
        xe = xe.max(p.x.abs() + p.w / 2.0);
        ye = ye.max(p.y.abs() + p.h / 2.0);
    }
    let (cx, cy) = (up05(xe + land.courtyard_excess), up05(ye + land.courtyard_excess));
    let mut o = String::new();
    let name = &s.name;
    let _ = writeln!(o, "(footprint \"{name}\"\n\t(version 20241229)\n\t(generator \"fpgen\")\n\t(layer \"F.Cu\")");
    let _ = writeln!(o, "\t(descr \"{} {}, IPC-7351B gull-wing density {} from {} ({}); REVIEW COPY, not used by the build\")", s.mpn, s.kind, s.density(), s.datasheet, s.datasheet_ref);
    let _ = writeln!(o, "\t(property \"Reference\" \"REF**\" (at 0 {:.2} 0) (layer \"F.SilkS\") (effects (font (size 1 1) (thickness 0.15))))", -(cy + 0.8));
    let _ = writeln!(o, "\t(property \"Value\" \"{name}\" (at 0 {:.2} 0) (layer \"F.Fab\") (effects (font (size 1 1) (thickness 0.15))))", cy + 0.8);
    let _ = writeln!(o, "\t(attr smd)");
    for p in pads {
        let _ = writeln!(o, "\t(pad \"{}\" smd roundrect (at {:.3} {:.3}) (size {:.3} {:.3}) (layers \"F.Cu\" \"F.Mask\" \"F.Paste\") (roundrect_rratio 0.25))", p.number, p.x, p.y, p.w, p.h);
    }
    // fab outline with pin-1 chamfer
    let (hx, hy, ch) = (bx / 2.0, by / 2.0, 0.5f64.min(bx / 4.0).min(by / 4.0));
    let pts = [(-hx + ch, -hy), (hx, -hy), (hx, hy), (-hx, hy), (-hx, -hy + ch)];
    for i in 0..5 {
        let (a, b) = (pts[i], pts[(i + 1) % 5]);
        let _ = writeln!(o, "\t(fp_line (start {:.2} {:.2}) (end {:.2} {:.2}) (stroke (width 0.1) (type solid)) (layer \"F.Fab\"))", a.0, a.1, b.0, b.1);
    }
    // silk: edges along the rows, kept clear of pads; pin-1 dot outside the courtyard-side pad
    let sy = by / 2.0 + 0.11;
    let sx = if quad { bx / 2.0 + 0.11 } else { (land.g_inner / 2.0 - 0.2).max(0.1).min(bx / 2.0 + 0.11) };
    for sgn in [-1.0, 1.0] {
        let _ = writeln!(o, "\t(fp_line (start {:.2} {:.2}) (end {:.2} {:.2}) (stroke (width 0.12) (type solid)) (layer \"F.SilkS\"))", -sx, sgn * sy, sx, sgn * sy);
    }
    if let Some(p1) = pads.first() {
        let _ = writeln!(o, "\t(fp_circle (center {:.2} {:.2}) (end {:.2} {:.2}) (stroke (width 0.2) (type solid)) (fill solid) (layer \"F.SilkS\"))", p1.x - p1.w / 2.0 - 0.35, p1.y, p1.x - p1.w / 2.0 - 0.3, p1.y);
    }
    let _ = writeln!(o, "\t(fp_rect (start {:.2} {:.2}) (end {:.2} {:.2}) (stroke (width 0.05) (type solid)) (fill no) (layer \"F.CrtYd\"))", -cx, -cy, cx, cy);
    let _ = writeln!(o, "\t(fp_text user \"${{REFERENCE}}\" (at 0 0 0) (layer \"F.Fab\") (effects (font (size 0.6 0.6) (thickness 0.1))))");
    if let Some((path, off)) = model {
        let _ = writeln!(o, "\t(model \"{}\"\n\t\t(offset (xyz {:.3} {:.3} {:.3}))\n\t\t(scale (xyz 1 1 1))\n\t\t(rotate (xyz 0 0 0))\n\t)", path, r2(off[0]), r2(off[1]), r2(off[2]));
    }
    o.push_str(")\n");
    o
}
