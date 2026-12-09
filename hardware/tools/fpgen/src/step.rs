//! Minimal STEP (ISO 10303-21) reader: pulls B-rep vertex coordinates (in mm) out of the file.
//! Vertex-only bounding boxes under-estimate curved bodies (a cylinder's vertices sit on its seam),
//! which is fine for the flat-faced plastic bodies and lead feet this tool checks.
use anyhow::{bail, Context, Result};
use std::collections::HashMap;
use std::path::Path;

pub struct StepModel {
    pub vertices: Vec<[f64; 3]>,
    pub scale_to_mm: f64,
    pub solids: usize,
    pub transforms: usize,
}

pub fn load(path: &Path) -> Result<StepModel> {
    let raw = std::fs::read(path).with_context(|| format!("reading {}", path.display()))?;
    let text = String::from_utf8_lossy(&raw);
    // Entities may span lines; split on ';' (no ';' occurs inside the quoted strings these models use).
    let mut points: HashMap<u32, [f64; 3]> = HashMap::new();
    let mut vertex_refs: Vec<u32> = Vec::new();
    let (mut solids, mut transforms) = (0usize, 0usize);
    let mut scale = 1.0;
    for stmt in text.split(';') {
        let s = stmt.trim_start();
        if !s.starts_with('#') {
            continue;
        }
        let Some(eq) = s.find('=') else { continue };
        let Ok(id) = s[1..eq].trim().parse::<u32>() else { continue };
        let body = s[eq + 1..].trim();
        if let Some(rest) = body.strip_prefix("CARTESIAN_POINT") {
            if let Some(a) = rest.rfind('(') {
                let b = rest[a..].find(')').map_or(rest.len(), |k| a + k);
                let nums: Vec<f64> = rest[a + 1..b].split(',').filter_map(|t| t.trim().parse().ok()).collect();
                if nums.len() == 3 {
                    points.insert(id, [nums[0], nums[1], nums[2]]);
                }
            }
        } else if let Some(rest) = body.strip_prefix("VERTEX_POINT") {
            if let Some(h) = rest.rfind('#') {
                let num: String = rest[h + 1..].chars().take_while(|c| c.is_ascii_digit()).collect();
                if let Ok(r) = num.parse() {
                    vertex_refs.push(r);
                }
            }
        } else if body.starts_with("MANIFOLD_SOLID_BREP") {
            solids += 1;
        } else if body.starts_with("ITEM_DEFINED_TRANSFORMATION") {
            transforms += 1;
        } else if body.contains("LENGTH_UNIT") && body.contains("SI_UNIT") {
            scale = if body.contains(".MILLI.") { 1.0 } else if body.contains(".CENTI.") { 10.0 } else if body.contains(".METRE.") { 1000.0 } else { 1.0 };
        } else if body.contains("LENGTH_UNIT") && body.to_ascii_uppercase().contains("INCH") {
            scale = 25.4;
        }
    }
    let vertices: Vec<[f64; 3]> =
        vertex_refs.iter().filter_map(|r| points.get(r)).map(|p| [p[0] * scale, p[1] * scale, p[2] * scale]).collect();
    if vertices.is_empty() {
        bail!("no B-rep vertices found in {}", path.display());
    }
    Ok(StepModel { vertices, scale_to_mm: scale, solids, transforms })
}

impl StepModel {
    pub fn bbox(&self) -> ([f64; 3], [f64; 3]) {
        let mut lo = [f64::MAX; 3];
        let mut hi = [f64::MIN; 3];
        for v in &self.vertices {
            for i in 0..3 {
                lo[i] = lo[i].min(v[i]);
                hi[i] = hi[i].max(v[i]);
            }
        }
        (lo, hi)
    }
}
