use anyhow::{Context, Result};
use serde::Deserialize;
use std::path::{Path, PathBuf};

#[derive(Debug, Deserialize, Clone)]
pub struct RefLand {
    pub pad_len: f64,
    pub pad_w: f64,
    /// pad-centre to pad-centre distance across the package (dual) or per axis (quad)
    pub center_span: f64,
    pub source: String,
}

#[derive(Debug, Deserialize, Clone)]
pub struct Spec {
    pub name: String,
    pub mpn: String,
    /// path to supplier STEP model, relative to the spec file
    pub step: String,
    /// optional footprint currently used in the design, relative to the spec file
    pub existing: Option<String>,
    pub datasheet: String,
    pub datasheet_ref: String,
    /// IPC-7351 density level: M (most), N (nominal), L (least)
    pub density: Option<String>,
    /// gullwing_dual | gullwing_quad
    pub kind: String,
    pub pins: usize,
    pub pitch: f64,
    /// dual only: occupied pitch slots per side, top to bottom (default: all pins/2 slots)
    pub left_slots: Option<Vec<usize>>,
    pub right_slots: Option<Vec<usize>>,
    /// overall lead span, tip to tip (datasheet E / D for quad), [min, max]
    pub span: [f64; 2],
    /// body length along the pin rows (dual) [min, max]
    pub body_d: [f64; 2],
    /// body width across the rows (dual) [min, max]
    pub body_e1: [f64; 2],
    pub height_max: f64,
    pub lead_b: [f64; 2],
    pub lead_l: [f64; 2],
    pub ref_land: Option<RefLand>,
    #[serde(skip)]
    pub dir: PathBuf,
}

pub fn load(path: &Path) -> Result<Spec> {
    let t = std::fs::read_to_string(path).with_context(|| format!("reading {}", path.display()))?;
    let mut s: Spec = toml::from_str(&t).with_context(|| format!("parsing {}", path.display()))?;
    s.dir = path.parent().unwrap_or(Path::new(".")).to_path_buf();
    Ok(s)
}

impl Spec {
    pub fn density(&self) -> char {
        self.density.as_deref().and_then(|d| d.chars().next()).unwrap_or('N').to_ascii_uppercase()
    }
}
