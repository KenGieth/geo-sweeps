"""Own parameter patch for pinned MIT Sparrow, applied only to licensed source.

No upstream/competitor tuned settings are imported. Defaults below are copied
from the pinned Sparrow configuration so an empty file preserves its defaults.
Run with a source directory; this script never compiles or starts a solver.
"""
import json,sys
from pathlib import Path

# name, upstream default, allowed low/high, integer, SparrowConfig field
PARAMETERS=[
 ('expl_patience',200,20,800,True,'expl_cfg.separator_config.iter_no_imprv_limit'),
 ('expl_strikes',3,1,10,True,'expl_cfg.separator_config.strike_limit'),
 ('expl_samples',50,8,200,True,'expl_cfg.separator_config.sample_config.n_container_samples'),
 ('expl_focused',25,4,100,True,'expl_cfg.separator_config.sample_config.n_focussed_samples'),
 ('expl_descents',3,1,8,True,'expl_cfg.separator_config.sample_config.n_coord_descents'),
 ('cmpr_patience',100,20,500,True,'cmpr_cfg.separator_config.iter_no_imprv_limit'),
 ('cmpr_strikes',5,1,10,True,'cmpr_cfg.separator_config.strike_limit'),
 ('cmpr_samples',50,8,200,True,'cmpr_cfg.separator_config.sample_config.n_container_samples'),
 ('cmpr_focused',25,4,100,True,'cmpr_cfg.separator_config.sample_config.n_focussed_samples'),
 ('cmpr_descents',3,1,8,True,'cmpr_cfg.separator_config.sample_config.n_coord_descents'),
 ('shrink_step',.001,.0001,.005,False,'expl_cfg.shrink_step'),
 ('cmpr_shrink_max',.0005,.0001,.005,False,'cmpr_cfg.shrink_range.0'),
 ('cmpr_shrink_min',.00001,.000001,.0001,False,'cmpr_cfg.shrink_range.1'),
 ('pool_stddev',.25,.05,1.,False,'expl_cfg.solution_pool_distribution_stddev'),
 ('large_cutoff',.75,.4,.95,False,'expl_cfg.large_item_ch_area_cutoff_percentile'),
 ('poles0',64,16,128,True,'cde_config.item_surrogate_config.n_pole_limits[0].0'),
 ('poles1',16,4,64,True,'cde_config.item_surrogate_config.n_pole_limits[1].0'),
 ('poles2',8,2,32,True,'cde_config.item_surrogate_config.n_pole_limits[2].0'),
 ('pole_area',.5,.3,.8,False,'cde_config.item_surrogate_config.ff_pole_area_ratio'),
 ('proxy_epsilon',.01,.0025,.04,False,None),
 ('gls_max_inc',2.,1.3,3.,False,None),
 ('gls_min_inc',1.2,1.01,1.5,False,None),
 ('gls_decay',.95,.8,.999,False,None),
]


def patch(root):
    root=Path(root)
    assert (root/'src/config.rs').exists()
    fields='\n'.join(f'    pub {n}: {"usize" if integer else "f32"},' for n,_,_,_,integer,_ in PARAMETERS)
    defaults='\n'.join(f'    {n}: {str(d) if integer else repr(float(d))+"f32"},' for n,d,_,_,integer,_ in PARAMETERS)
    parse=[]
    for n,_,low,high,integer,_ in PARAMETERS:
        parse.append(f'''    if let Some(value) = values.get("{n}") {{
        let x = value.as_f64().ok_or_else(|| anyhow::anyhow!("non-numeric {n}"))?;
        anyhow::ensure!(x.is_finite() && x >= {float(low)}f64 && x <= {float(high)}f64{ ' && x.fract() == 0.0' if integer else ''}, "out of range {n}");
        result.{n} = x as { 'usize' if integer else 'f32' };
    }}''')
    assignments='\n'.join(f'    config.{field} = t.{n};' for n,_,_,_,_,field in PARAMETERS if field)
    known=', '.join('"'+p[0]+'"' for p in PARAMETERS)
    text='''//! Original E2E tuning adapter. Gap policy and final checker are unchanged.
use std::sync::OnceLock;
use crate::config::SparrowConfig;
#[derive(Debug, Clone, Copy)]
pub struct Tuning {
FIELDS
}
pub const DEFAULT: Tuning = Tuning {
DEFAULTS
};
static TUNING: OnceLock<Tuning> = OnceLock::new();
#[inline]
pub fn get() -> &'static Tuning { TUNING.get().unwrap_or(&DEFAULT) }
pub fn parse_json(text: &str) -> anyhow::Result<Tuning> {
    let value: serde_json::Value = serde_json::from_str(text)?;
    let values = value.as_object().ok_or_else(|| anyhow::anyhow!("tuning must be an object"))?;
    let known = [KNOWN];
    anyhow::ensure!(values.keys().all(|k| known.contains(&k.as_str())), "unknown tuning parameter");
    let mut result = DEFAULT;
PARSE
    anyhow::ensure!(result.cmpr_shrink_min <= result.cmpr_shrink_max, "inverted shrink range");
    anyhow::ensure!(result.poles0 >= result.poles1 && result.poles1 >= result.poles2, "non-monotone poles");
    anyhow::ensure!(result.gls_max_inc >= result.gls_min_inc, "inverted GLS multipliers");
    Ok(result)
}
pub fn apply_file(path: &str, config: &mut SparrowConfig) -> anyhow::Result<()> {
    let t = parse_json(&std::fs::read_to_string(path)?)?;
    TUNING.set(t).map_err(|_| anyhow::anyhow!("tuning already initialized"))?;
ASSIGNMENTS
    log::info!("[E2E] CLI tuning: {:?}", t);
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn defaults_match_upstream() { let t=parse_json("{}").unwrap(); assert_eq!(t.expl_patience,200); assert_eq!(t.proxy_epsilon,0.01); }
    #[test] fn rejects_unknown_key() { assert!(parse_json(r#"{"unknown":1}"#).is_err()); }
    #[test] fn rejects_fractional_count() { assert!(parse_json(r#"{"poles0":64.5}"#).is_err()); }
    #[test] fn rejects_invalid_ranges() { assert!(parse_json(r#"{"gls_decay":2}"#).is_err()); assert!(parse_json(r#"{"poles0":16,"poles1":32}"#).is_err()); }
    #[test] fn accepts_valid_override() { let t=parse_json(r#"{"expl_patience":100,"gls_decay":0.9}"#).unwrap(); assert_eq!(t.expl_patience,100); assert_eq!(t.gls_decay,0.9); }
}
'''.replace('FIELDS',fields).replace('DEFAULTS',defaults).replace('KNOWN',known).replace('PARSE','\n'.join(parse)).replace('ASSIGNMENTS',assignments)
    target=root/'src/e2e_tune.rs';assert not target.exists(),'Do not patch twice'
    target.write_text(text,encoding='utf8')
    lib=root/'src/lib.rs';lib.write_text(lib.read_text(encoding='utf8')+'\npub mod e2e_tune;\n',encoding='utf8')
    args=root/'cli/src/args.rs';content=args.read_text(encoding='utf8')
    marker='    pub workers: Option<NonZeroUsize>,';assert content.count(marker)==1
    content=content.replace(marker,marker+'\n\n    /// JSON overrides of E2E research parameters; empty object keeps upstream defaults.\n    #[arg(long)]\n    pub tune_file: Option<String>,')
    marker='    pub fn apply_config_overrides(&self, config: &mut SparrowConfig) {';assert content.count(marker)==1
    content=content.replace(marker,marker+'\n        if let Some(path) = &self.tune_file { sparrow::e2e_tune::apply_file(path, config).expect("invalid E2E CLI tuning"); }')
    args.write_text(content,encoding='utf8')
    for name in ['src/quantify/mod.rs','src/quantify/simd/mod.rs']:
        p=root/name;content=p.read_text(encoding='utf8')
        marker='use crate::consts::OVERLAP_PROXY_EPSILON_DIAM_RATIO;';assert content.count(marker)==1
        content=content.replace(marker,'').replace('OVERLAP_PROXY_EPSILON_DIAM_RATIO','crate::e2e_tune::get().proxy_epsilon')
        p.write_text(content,encoding='utf8')
    p=root/'src/quantify/tracker.rs';content=p.read_text(encoding='utf8')
    marker='use crate::consts::{GLS_WEIGHT_DECAY, GLS_WEIGHT_MAX, GLS_WEIGHT_MAX_INC_RATIO, GLS_WEIGHT_MIN_INC_RATIO};';assert content.count(marker)==1
    content=content.replace(marker,'use crate::consts::GLS_WEIGHT_MAX;')
    for before,after in [('GLS_WEIGHT_DECAY','gls_decay'),('GLS_WEIGHT_MAX_INC_RATIO','gls_max_inc'),('GLS_WEIGHT_MIN_INC_RATIO','gls_min_inc')]:
        content=content.replace(before,'crate::e2e_tune::get().'+after)
    p.write_text(content,encoding='utf8')
    print(json.dumps(dict(parameters=len(PARAMETERS),source=str(root),checker_changed=False)))


if __name__=='__main__':patch(sys.argv[1])
