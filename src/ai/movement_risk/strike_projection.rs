//! Evaluate a next-turn strike only when a candidate could need it.

use super::*;
use crate::ai::attack_envelopes::AttackBounds;
use crate::ai::IncomingDamage;
use std::cell::OnceCell;
use std::rc::Rc;

// A route can test many tiles. Compute each enemy's raw reach on the
// first plausible tile and its fresh-turn strikes on the first raw miss.
#[derive(Clone)]
struct Projection {
    id: u32,
    raw: OnceCell<Arc<EnvelopeReach>>,
    bounds: Option<(Pos, i32)>,
    combined: OnceCell<Arc<EnvelopeReach>>,
}

impl Projection {
    fn raw(&self, g: &Game) -> &Arc<EnvelopeReach> {
        self.raw
            .get_or_init(|| Arc::new(EnvelopeReach::from_tiles(g.attack_reach(self.id))))
    }

    fn complete(&self, g: &Game, pid: usize) -> &EnvelopeReach {
        self.combined.get_or_init(|| {
            EnvelopeReach::including_strikes(
                Some(self.raw(g)),
                crate::ai::advanced::movement_strike_reach(g, pid, self.id),
            )
        })
    }

    fn covers(&self, g: &Game, pid: usize, pos: Pos) -> bool {
        if let Some(reach) = self.combined.get() {
            return reach.contains(&pos);
        }
        if let Some((origin, radius)) = self.bounds {
            if g.wdist_capped(origin, pos, radius) > radius {
                return false;
            }
        }
        self.raw(g).contains(&pos) || self.complete(g, pid).contains(&pos)
    }
}

#[derive(Clone)]
pub(super) struct Projections(Rc<Vec<Projection>>, Option<Arc<AttackBounds>>);

impl Projections {
    pub(super) fn retain(&mut self, visible: impl Fn(u32) -> bool) {
        let old = self.0.len();
        Rc::make_mut(&mut self.0).retain(|row| visible(row.id));
        if self.0.len() != old {
            self.1 = None;
        }
    }

    pub(super) fn includes(&self, id: u32) -> bool {
        self.0.iter().any(|row| row.id == id)
    }

    pub(super) fn attackers<'a>(
        &'a self,
        g: &'a Game,
        pid: usize,
        pos: Pos,
    ) -> impl Iterator<Item = u32> + 'a {
        // Unit order and index slots coincide unless detection or the
        // caller filtered the roster. Filtered frames use the row test.
        let indexed = self
            .1
            .iter()
            .flat_map(move |bounds| bounds.candidates(g, pos));
        let scan = 0..if self.1.is_none() { self.0.len() } else { 0 };
        indexed.chain(scan).filter_map(move |slot| {
            let row = &self.0[slot];
            row.covers(g, pid, pos).then_some(row.id)
        })
    }

    pub(super) fn damage(&self, g: &Game, pid: usize, uid: u32, pos: Pos) -> IncomingDamage {
        BasicAi::incoming_damage_from(g, pid, uid, pos, self.attackers(g, pid, pos))
    }

    #[cfg(test)]
    pub(super) fn contents(&self, g: &Game, pid: usize) -> Vec<(u32, Vec<Pos>)> {
        self.0
            .iter()
            .map(|row| (row.id, row.complete(g, pid).iter().copied().collect()))
            .collect()
    }
}

#[derive(Default)]
pub(super) struct MovementReachCache {
    table: Option<(Arc<AttackBounds>, u64, Projections)>,
    snapshot: Option<(Arc<AttackEnvelopes>, Projections)>,
}

impl MovementReachCache {
    pub(super) fn project(&mut self, ai: &BasicAi, g: &Game, pid: usize) -> Projections {
        // Only the bounding disks survive an own move. A materialized
        // strike still needs the full board key, including our blockers.
        let _memo = g.query_memo();
        let snapshot = ai
            .envelope_cache_across_own_moves
            .then(|| ai.enemy_attack_envelopes(g, pid));
        if let (Some(source), Some((old, table))) = (&snapshot, &self.snapshot) {
            if Arc::ptr_eq(old, source) {
                return table.clone();
            }
        }
        let bounds = ai.attack_bounds(g, pid);
        let fingerprint = BasicAi::attack_envelope_fingerprint(g, None);
        if snapshot.is_none() {
            if let Some((old, stamp, table)) = &self.table {
                if Arc::ptr_eq(old, &bounds) && *stamp == fingerprint {
                    return table.clone();
                }
            }
        }
        let mut rows = Vec::with_capacity(bounds.enemies.len());
        for enemy in &bounds.enemies {
            let unit = &g.units[&enemy.id];
            if !g.unit_detected_by(unit, pid) {
                continue;
            }
            let air = g.rules.units[unit.kind].domain.as_deref() == Some("air");
            let row = Projection {
                id: enemy.id,
                raw: OnceCell::new(),
                bounds: (enemy.radius != i32::MAX && !air).then_some((enemy.origin, enemy.radius)),
                combined: OnceCell::new(),
            };
            // The evaluator deliberately freezes the first table over
            // own moves. Take its raw reach and force the union now.
            if let Some(source) = &snapshot {
                let reach = source
                    .binary_search_by_key(&enemy.id, |(id, _)| *id)
                    .map(|i| Arc::clone(&source[i].1))
                    .unwrap_or_default();
                row.raw.set(reach).expect("new row");
                row.complete(g, pid);
            } else if row.bounds.is_none() {
                row.complete(g, pid);
            }
            if BasicAi::envelope_audit_enabled() && snapshot.is_none() {
                if let Some((origin, radius)) = row.bounds {
                    let mut strikes = g.attack_reach(row.id);
                    strikes.extend(crate::ai::advanced::movement_strike_reach(g, pid, row.id));
                    assert!(
                        strikes
                            .into_iter()
                            .all(|p| g.wdist_capped(origin, p, radius) <= radius),
                        "movement bound on turn {} for unit {}",
                        g.turn,
                        row.id
                    );
                }
            }
            rows.push(row);
        }
        let indexed =
            (snapshot.is_none() && rows.len() == bounds.enemies.len()).then(|| Arc::clone(&bounds));
        let table = Projections(Rc::new(rows), indexed);
        if let Some(source) = snapshot {
            self.snapshot = Some((source, table.clone()));
        } else {
            self.table = Some((bounds, fingerprint, table.clone()));
        }
        table
    }
}

#[cfg(test)]
mod tests;
