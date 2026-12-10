//! Tiny KiCad S-expression reader, enough to pull pad geometry out of an existing .kicad_mod.
#[derive(Debug, Clone)]
pub enum Sx {
    Atom(String),
    List(Vec<Sx>),
}

pub fn parse(src: &str) -> Sx {
    let b: Vec<char> = src.chars().collect();
    let mut i = 0;
    let mut stack: Vec<Vec<Sx>> = vec![vec![]];
    while i < b.len() {
        match b[i] {
            '(' => {
                stack.push(vec![]);
                i += 1;
            }
            ')' => {
                let done = stack.pop().unwrap_or_default();
                if let Some(top) = stack.last_mut() {
                    top.push(Sx::List(done));
                }
                i += 1;
            }
            '"' => {
                let mut s = String::new();
                i += 1;
                while i < b.len() && b[i] != '"' {
                    if b[i] == '\\' && i + 1 < b.len() {
                        i += 1;
                    }
                    s.push(b[i]);
                    i += 1;
                }
                i += 1;
                stack.last_mut().unwrap().push(Sx::Atom(s));
            }
            c if c.is_whitespace() => i += 1,
            _ => {
                let mut s = String::new();
                while i < b.len() && !b[i].is_whitespace() && b[i] != '(' && b[i] != ')' {
                    s.push(b[i]);
                    i += 1;
                }
                stack.last_mut().unwrap().push(Sx::Atom(s));
            }
        }
    }
    let mut top = stack.swap_remove(0);
    if top.len() == 1 { top.remove(0) } else { Sx::List(top) }
}

impl Sx {
    pub fn list(&self) -> &[Sx] {
        match self {
            Sx::List(v) => v,
            _ => &[],
        }
    }
    pub fn atom(&self) -> Option<&str> {
        match self {
            Sx::Atom(s) => Some(s),
            _ => None,
        }
    }
    pub fn head(&self) -> Option<&str> {
        self.list().first().and_then(|x| x.atom())
    }
    pub fn find(&self, name: &str) -> Option<&Sx> {
        self.list().iter().find(|x| x.head() == Some(name))
    }
    pub fn nums(&self) -> Vec<f64> {
        self.list().iter().skip(1).filter_map(|x| x.atom()?.parse().ok()).collect()
    }
}

#[derive(Debug, Clone)]
pub struct Pad {
    pub number: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// Signal copper pads (numbered, on F.Cu) of an existing footprint, rotation folded into w/h.
pub fn pads(src: &str) -> Vec<Pad> {
    let root = parse(src);
    let mut out = vec![];
    for it in root.list() {
        if it.head() != Some("pad") {
            continue;
        }
        let l = it.list();
        let number = l.get(1).and_then(|x| x.atom()).unwrap_or("").to_string();
        if number.is_empty() || !matches!(l.get(2).and_then(|x| x.atom()), Some("smd") | Some("thru_hole")) {
            continue;
        }
        let on_cu = it.find("layers").map(|ly| ly.list().iter().any(|a| a.atom().map_or(false, |s| s == "F.Cu" || s == "F&Cu" || s == "*.Cu"))).unwrap_or(false);
        if !on_cu {
            continue;
        }
        let at = it.find("at").map(|a| a.nums()).unwrap_or_default();
        let sz = it.find("size").map(|a| a.nums()).unwrap_or_default();
        if at.len() < 2 || sz.len() < 2 {
            continue;
        }
        let rot = at.get(2).copied().unwrap_or(0.0);
        let (w, h) = if ((rot / 90.0).round() as i64).rem_euclid(2) == 1 { (sz[1], sz[0]) } else { (sz[0], sz[1]) };
        out.push(Pad { number, x: at[0], y: at[1], w, h });
    }
    out
}
