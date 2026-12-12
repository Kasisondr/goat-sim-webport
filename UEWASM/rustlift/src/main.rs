// uewlift: the fast lifter. build.py (recompile with lifter="rust") writes a job file describing each module, runs this,
// and reads back the roots and the unsupported-instruction counts; the C it writes matches the Python lifter's.
mod func;
mod prog;
mod sse;
mod x87;

use rayon::prelude::*;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};

use func::{Ctx, Func};
use prog::{Module, Program};

const XFL_DECL: &str = "#ifdef _MSC_VER\nextern __declspec(thread) uint64_t rt_xfl;\n#else\nextern _Thread_local uint64_t rt_xfl;\n#endif";

fn arr_u64(v: &Value) -> Vec<u64> {
    v.as_array().map(|a| a.iter().map(|x| x.as_u64().unwrap()).collect()).unwrap_or_default()
}

fn pairs(v: &Value) -> Vec<(u64, u64)> {
    v.as_array().map(|a| a.iter().map(|p| (p[0].as_u64().unwrap(), p[1].as_u64().unwrap())).collect()).unwrap_or_default()
}

struct Rx {
    r_use: Regex,
    r_write: Regex,
    x_ref: Regex,
    x_write: Regex,
    f_ref: Regex,
}

impl Rx {
    fn new() -> Self {
        Self {
            r_use: Regex::new(r"\bR\((\d+)\)").unwrap(),
            r_write: Regex::new(r"\bR\((\d+)\)\s*(?:[-+&|^]|<<|>>)?=([^=]|$)").unwrap(),
            x_ref: Regex::new(r"c->x\[(\d+)\]").unwrap(),
            x_write: Regex::new(r"&c->x\[(\d+)\]|c->x\[(\d+)\](?:\.\w+\[\d+\])?\s*(?:[-+*/&|^]|<<|>>)?=([^=]|$)").unwrap(),
            f_ref: Regex::new(r"\bF_([0-9a-f]+)\b").unwrap(),
        }
    }
}

/// SPILL/FILL/FILLV expansion and XMM locals (build.py regs_local)
fn regs_local(rx: &Rx, body: Vec<String>, bits: u32, trim_spills: bool) -> (Vec<String>, Vec<u32>) {
    const VOLATILE: [u32; 8] = [0, 1, 2, 4, 8, 9, 10, 11];
    let text = body.join("\n");
    let used: BTreeSet<u32> = rx.r_use.captures_iter(&text).map(|c| c[1].parse().unwrap()).collect();
    let wrote: BTreeSet<u32> = rx.r_write.captures_iter(&text).map(|c| c[1].parse().unwrap()).collect();
    let mut spill: String = wrote.iter().map(|n| format!("c->r[{n}] = r{n}_; ")).collect();
    let mut fill: String = used.iter().map(|n| format!("r{n}_ = c->r[{n}]; ")).collect();
    let mut fillv: String = used.iter().filter(|n| VOLATILE.contains(n) || bits == 32).map(|n| format!("r{n}_ = c->r[{n}]; ")).collect();
    let mut xused: Vec<u32> = vec![];
    let mut xw: BTreeSet<u32> = BTreeSet::new();
    let local_xmm = !text.contains("rt_fxsave(") && !text.contains("rt_fxrstor(") && !text.contains("setjmp(");
    if local_xmm {
        let xs: BTreeSet<u32> = rx.x_ref.captures_iter(&text).map(|c| c[1].parse().unwrap()).collect();
        xw = rx.x_write.captures_iter(&text)
            .map(|c| c.get(1).or(c.get(2)).unwrap().as_str().parse().unwrap()).collect();
        xused = xs.iter().copied().collect();
        spill += &xw.iter().map(|n| format!("c->x[{n}] = x{n}_; ")).collect::<String>();
        fill += &xs.iter().map(|n| format!("x{n}_ = c->x[{n}]; ")).collect::<String>();
        fillv += &xs.iter().filter(|n| **n < 6 || bits == 32).map(|n| format!("x{n}_ = c->x[{n}]; ")).collect::<String>();
    }
    // An x86 CALL followed by FILLV reloads every localized register. Until a label (a possible
    // control-flow join) or another kind of runtime boundary, only later writes need spilling.
    let mut dirty: Option<(u32, u32)> = None;
    let track = trim_spills && bits == 32 && local_xmm && text.contains("FILLV();");
    let out = body.into_iter().map(|line| {
        let mut partial = String::new();
        let mut current = &spill;
        if track {
            if line.starts_with("L_") { dirty = None; }
            if let Some((r, x)) = &mut dirty {
                let (prefix, tail) = line.split_once("SPILL(); ").map_or((line.as_str(), None), |(a, b)| (a, Some(b)));
                for m in rx.r_write.captures_iter(prefix) { *r |= 1u32 << m[1].parse::<u32>().unwrap(); }
                for m in rx.x_write.captures_iter(prefix) {
                    *x |= 1u32 << m.get(1).or(m.get(2)).unwrap().as_str().parse::<u32>().unwrap();
                }
                if let Some(tail) = tail {
                    if !tail.contains("SPILL(); ") {
                        partial.extend(wrote.iter().filter(|n| *r & (1u32 << **n) != 0).map(|n| format!("c->r[{n}] = r{n}_; ")));
                        partial.extend(xw.iter().filter(|n| *x & (1u32 << **n) != 0).map(|n| format!("c->x[{n}] = x{n}_; ")));
                        current = &partial;
                    }
                    dirty = None;
                }
            }
            if line.contains("FILLV();") { dirty = Some((0, 0)); }
        }
        let line = if local_xmm { rx.x_ref.replace_all(&line, "x${1}_").into_owned() } else { line };
        line.replace("SPILL(); ", current).replace("FILLV();", &fillv).replace("FILL();", &fill)
    }).collect();
    (out, xused)
}

#[cfg(test)]
mod register_tests {
    use super::{regs_local, Rx};

    #[test]
    fn trims_register_writes_between_calls_but_not_at_joins() {
        let body = [
            "L_400000:",
            "R(0) = 4; R(1) = 7; c->x[0].d[0] = 3;",
            "R(4) -= 4; SPILL(); F_400100(c); FILLV();",
            "R(0) += 1;",
            "R(4) -= 4; SPILL(); F_400200(c); FILLV();",
            "L_400010:",
            "R(4) += 4; SPILL(); return;",
        ].map(str::to_owned).to_vec();
        let rx = Rx::new();
        let (reference, _) = regs_local(&rx, body.clone(), 32, false);
        let (trimmed, _) = regs_local(&rx, body, 32, true);
        assert_eq!(reference[2], trimmed[2]);
        assert_eq!(reference[6], trimmed[6]);
        assert!(trimmed[4].contains("c->r[0] = r0_; c->r[4] = r4_; F_400200(c);"));
        assert!(!trimmed[4].contains("c->r[1] = r1_"));
        assert!(!trimmed[4].contains("c->x[0] = x0_"));
        assert!(trimmed[4].contains("x0_ = c->x[0];"));
    }
}

/// written the way Python's write_text does (CRLF on Windows), so switching lifters doesn't touch unchanged files
fn write_if_changed(path: &Path, text: &str) {
    let text = if cfg!(windows) { text.replace('\n', "\r\n") } else { text.to_string() };
    if let Ok(old) = std::fs::read_to_string(path) {
        if old == text {
            return;
        }
    }
    std::fs::write(path, text).expect("write");
}

struct Chunk {
    prog: usize,
    roots: Vec<u64>,
    out: PathBuf,
}

fn main() {
    let job_path = std::env::args().nth(1).expect("usage: uewlift <job.json>");
    let job: Value = serde_json::from_str(&std::fs::read_to_string(&job_path).expect("job")).expect("job json");
    let gen = PathBuf::from(job["gen"].as_str().unwrap());
    let chunk = job["chunk"].as_u64().unwrap_or(400) as usize;
    let lo = job["lo"].as_u64().unwrap();
    let trim_spills = std::env::var("UEW_TRIM_SPILLS").unwrap_or_default();
    let trim_units: HashSet<_> = trim_spills.split(',').collect();
    let span: &'static [u8] = Box::leak(std::fs::read(job["image"].as_str().unwrap()).expect("image").into_boxed_slice());
    let sse_h = std::fs::read_to_string(Path::new(job["runtime"].as_str().unwrap()).join("sse.h")).expect("sse.h");
    let generic: HashSet<String> = Regex::new(r"(?m)^XFN\((\w+)\)").unwrap().captures_iter(&sse_h).map(|c| c[1].to_string()).collect();

    let t0 = std::time::Instant::now();
    let modules: Vec<Module> = job["modules"].as_array().unwrap().iter().map(|m| {
        let base = m["base"].as_u64().unwrap();
        let size = m["image_size"].as_u64().unwrap();
        let s = (base - lo) as usize;
        let e = (s + size as usize).min(span.len());
        Module {
            base,
            bits: m["bits"].as_u64().unwrap() as u32,
            img: &span[s..e],
            image_size: size,
            entry_rva: m["entry_rva"].as_u64().unwrap(),
            sections: m["sections"].as_array().unwrap().iter()
                .map(|x| (x[0].as_u64().unwrap(), x[1].as_u64().unwrap(), x[2].as_bool().unwrap())).collect(),
            functions: pairs(&m["functions"]),
            unwind: arr_u64(&m["unwind"]).into_iter().collect(),
            family: pairs(&m["family"]).into_iter().collect(),
            exports: arr_u64(&m["exports"]),
            tls_callbacks: arr_u64(&m["tls_callbacks"]),
            relocs: arr_u64(&m["relocs"]),
            sj_slots: arr_u64(&m["sj_slots"]).into_iter().collect(),
            inline_crt_tables: m["inline_crt_tables"].as_bool().unwrap_or(false),
        }
    }).collect();
    let progs: Vec<Program> = modules.into_par_iter().map(|m| {
        let mut p = Program::new(m);
        p.discover();
        p
    }).collect();
    let t_disc = t0.elapsed().as_secs_f64();

    let mut all_roots: HashSet<u64> = HashSet::new();
    for p in &progs {
        all_roots.extend(p.blocks.keys().copied());
    }
    let mut chunks: Vec<Chunk> = vec![];
    for (pi, p) in progs.iter().enumerate() {
        let mut mroots: Vec<u64> = p.blocks.keys().copied().collect();
        mroots.sort();
        for ch in mroots.chunks(chunk) {
            let n = chunks.len();
            chunks.push(Chunk { prog: pi, roots: ch.to_vec(), out: gen.join(format!("funcs_{:04}.c", n)) });
        }
    }
    let rx = Rx::new();
    let results: Vec<(BTreeMap<String, u64>, BTreeMap<String, Vec<String>>, u64)> = chunks.par_iter().map(|ch| {
        let trim_chunk = trim_spills == "1" || ch.out.file_name().and_then(|name| name.to_str())
            .is_some_and(|name| trim_units.contains(name));
        let p = &progs[ch.prog];
        let ctx = Ctx { p, roots: &all_roots, generic: &generic };
        let mut cache = HashMap::new();
        let mut fl_cache = HashMap::new();
        let mut unsupported: Vec<(String, u64)> = vec![];
        let mut out: Vec<String> = vec!["#define LIFTED 1".into(), "#include \"rt.h\"".into(), "#include \"funcs.h\"".into(), String::new()];
        let mut bad = 0u64;
        for &r in &ch.roots {
            let labels = &p.blocks[&r];
            let (body, entry) = {
                let mut f = Func { c: &ctx, labels, out: vec![], ins: Default::default(), cas: false, cache: &mut cache,
                                   fl_cache: &mut fl_cache, unsupported: &mut unsupported };
                bad += f.lift() as u64;
                let entry = if p.func_start(r) || !f.flags_live(r) { "2" } else { "rt_xfl" };
                (std::mem::take(&mut f.out), entry)
            };
            out.push(format!("void F_{:x}(CPU* __restrict c) {{", r));
            let (mut body, xused) = regs_local(&rx, body, p.m.bits, trim_chunk);
            let used: BTreeSet<u32> = body.iter().flat_map(|l| rx.r_use.captures_iter(l).map(|c| c[1].parse::<u32>().unwrap()).collect::<Vec<_>>()).collect();
            let mut decl = if used.is_empty() { String::new() } else {
                format!(" uint64_t {};", used.iter().map(|n| format!("r{n}_ = c->r[{n}]")).collect::<Vec<_>>().join(", "))
            };
            if !xused.is_empty() {
                decl += &format!(" XMM {};", xused.iter().map(|n| format!("x{n}_ = c->x[{n}]")).collect::<Vec<_>>().join(", "));
            }
            out.push(format!("    uint8_t* const mem_ = MEM; Flags F = {{0}}; F.fop = F_RAW; F.rawfl = {entry}; F.fsz = 64;{decl}"));
            if body.iter().any(|l| l.contains("setjmp(")) {
                body = body.into_iter().map(|l| l.replace("TAIL ", "")).collect();
            }
            out.extend(body);
            out.push("}".into());
            out.push(String::new());
        }
        let mut text = out.join("\n");
        if text.contains("rt_sj_slot(") || text.contains("rt_sj_slot32(") {
            text = text.replacen("#include \"funcs.h\"", "#include \"funcs.h\"\n#include <setjmp.h>\njmp_buf* rt_sj_slot(CPU* c, uint64_t jb, uint64_t frame, uint64_t rip);\njmp_buf* rt_sj_slot32(CPU* c, uint64_t jb, uint64_t rip);", 1);
        }
        if text.contains("rt_xfl") {
            text = text.replacen("#include \"funcs.h\"", &format!("#include \"funcs.h\"\n{XFL_DECL}"), 1);
        }
        let mut called: Vec<u64> = rx.f_ref.captures_iter(&text).map(|c| u64::from_str_radix(&c[1], 16).unwrap()).collect::<BTreeSet<_>>().into_iter().collect();
        called.sort_by_key(|v| format!("{:x}", v));
        let decls: String = called.iter().map(|n| format!("void F_{:x}(CPU* __restrict);\n", n)).collect();
        text = text.replacen("#include \"funcs.h\"", decls.trim_end_matches('\n'), 1);
        write_if_changed(&ch.out, &text);
        let mut u: BTreeMap<String, u64> = BTreeMap::new();
        let mut at: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for (m, a) in unsupported {
            *u.entry(m.clone()).or_default() += 1;
            let e = at.entry(m).or_default();
            if e.len() < 5 {
                e.push(format!("0x{:x}", a));
            }
        }
        (u, at, bad)
    }).collect();
    let t_lift = t0.elapsed().as_secs_f64() - t_disc;

    let mods: Vec<Value> = progs.iter().map(|p| {
        let mut r: Vec<u64> = p.blocks.keys().copied().collect();
        r.sort();
        json!({ "roots": r })
    }).collect();
    let ch: Vec<Value> = results.into_iter().map(|(u, at, bad)| json!({ "u": u, "at": at, "bad": bad })).collect();
    let out = json!({ "modules": mods, "chunks": ch, "files": chunks.len(), "seconds": [t_disc, t_lift] });
    println!("{}", out);
}
