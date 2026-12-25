//! Track small batches of unit edits between attack reach queries.
//! The same edits update the board fingerprint and locate changed units.

use super::{vision_avalanche, Unit, Units};

// A typical query follows a move by one unit. Bulk edits and roster changes
// discard the journal and let the next query take a new baseline.
#[derive(Clone, Default)]
pub(super) struct ReachRoster {
    before: u64,
    hash: u64,
    pending: bool,
    ids: [u32; 8],
    count: usize,
}

impl ReachRoster {
    fn changes(&self) -> &[u32] {
        &self.ids[..self.count]
    }
}

impl Unit {
    /// Hash the ID together with every field of EnvelopeUnit before combining
    /// contributions. Swapping two units' positions must change the answer.
    fn reach_contribution(&self) -> u64 {
        let mix = |hash: u64, value: u64| {
            let h = (hash ^ value).wrapping_mul(0x9e37_79b9_7f4a_7c15);
            h ^ (h >> 29)
        };
        let coords = |(x, y): (i32, i32)| (u64::from(x as u32) << 32) | u64::from(y as u32);
        let patrol = self.air_patrol.then_some(self.air_patrol_pos).flatten();
        let flags = u64::from(self.formation)
            | (u64::from(self.zoc_stopped) << 8)
            | (u64::from(self.started_turn_in_zoc) << 9)
            | (u64::from(self.acted) << 10)
            | (u64::from(self.moved) << 11)
            | (u64::from(self.linked_to.is_some()) << 12)
            | (u64::from(patrol.is_some()) << 13)
            | (u64::from(self.linked_to.unwrap_or_default()) << 32);
        let identity = (u64::from(self.id) << 32) | u64::from(self.kind.id());
        let h = mix(
            mix(
                mix(vision_avalanche(identity), self.owner as u64),
                coords(self.pos),
            ),
            flags,
        );
        vision_avalanche(patrol.map_or(h, |p| mix(h, coords(p))))
    }
}

impl Units {
    /// Remove the old contribution once, before the first write to each ID.
    /// Reads add the final value, including after unchecked mutable access.
    pub(super) fn record_reach_edit(&mut self, id: u32) {
        let slot = self.15.get_mut();
        let Some(journal) = slot else { return };
        if !journal.pending {
            journal.pending = true;
            journal.before = journal.hash;
            journal.count = 0;
        } else if journal.changes().contains(&id) {
            return;
        }
        if journal.count == journal.ids.len() {
            *slot = None;
            return;
        }
        journal.hash ^= self.0.get(&id).expect("existing unit").reach_contribution();
        journal.ids[journal.count] = id;
        journal.count += 1;
    }

    pub(crate) fn reach_fold(&self, skip: Option<usize>) -> u64 {
        if let Some(owner) = skip {
            return self
                .values()
                .filter(|u| u.owner != owner)
                .fold(0, |h, u| h ^ u.reach_contribution());
        }
        let mut slot = self.15.borrow_mut();
        let journal = slot.get_or_insert_with(|| ReachRoster {
            hash: self.values().fold(0, |h, u| h ^ u.reach_contribution()),
            ..ReachRoster::default()
        });
        if journal.pending {
            journal.ids[..journal.count].sort_unstable();
            for i in 0..journal.count {
                journal.hash ^= self[&journal.ids[i]].reach_contribution();
            }
            journal.pending = false;
        }
        journal.hash
    }

    /// A planner can alternate between clones or skip an intermediate read.
    /// Only use a journal joining exactly the two requested snapshots.
    pub(crate) fn reach_edits(&self, before: u64, after: u64) -> Option<impl Iterator<Item = u32>> {
        let slot = self.15.borrow();
        let journal = slot.as_ref()?;
        (!journal.pending && journal.count > 0 && journal.before == before && journal.hash == after)
            .then(|| journal.ids.into_iter().take(journal.count))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::Game;

    fn check(units: &Units) -> u64 {
        let fresh = units.values().fold(0, |h, u| h ^ u.reach_contribution());
        assert_eq!(units.reach_fold(None), fresh);
        fresh
    }

    #[test]
    fn edits_are_local_to_each_branch_and_combine_repeated_writes() {
        let mut g = Game::new_full(2, 24, 16, 80, 100, 0, false);
        let a = g.player_unit_ids(0)[0];
        let b = g.player_unit_ids(1)[0];
        let start = check(&g.units);
        let (pa, pb) = (g.units[&a].pos, g.units[&b].pos);
        g.units.update_in_place(&b, |u| u.pos = pa);
        let mut branch = g.clone();
        g.units[&a].pos = pb;
        g.units[&a].moved = true;
        g.units[&a].moved = false;
        let swapped = check(&g.units);
        assert_ne!(swapped, start);
        let mut expected = [a, b];
        expected.sort_unstable();
        assert_eq!(
            g.units
                .reach_edits(start, swapped)
                .unwrap()
                .collect::<Vec<_>>(),
            expected
        );

        branch.units[&b].pos = pb;
        assert_eq!(check(&branch.units), start);
        assert!(branch.units.reach_edits(swapped, start).is_none());
        g.units[&a].formation += 1;
        let next = check(&g.units);
        assert!(g.units.reach_edits(start, next).is_none());
        assert_eq!(
            g.units
                .reach_edits(swapped, next)
                .unwrap()
                .collect::<Vec<_>>(),
            [a]
        );
    }

    #[test]
    fn overflow_bulk_and_structural_edits_require_a_full_comparison() {
        let mut g = Game::new_full(2, 24, 16, 82, 100, 0, false);
        let ids: Vec<_> = (0..9)
            .map(|i| g.spawn_test_unit("warrior", 1, (i, 6)))
            .collect();
        let start = check(&g.units);
        for &id in &ids {
            g.units[&id].acted = true;
        }
        let after = check(&g.units);
        assert!(g.units.reach_edits(start, after).is_none());
        for u in g.units.values_mut() {
            u.moved = !u.moved;
        }
        let bulk = check(&g.units);
        assert!(g.units.reach_edits(after, bulk).is_none());
        g.remove_unit(ids[0]);
        g.spawn_test_unit("archer", 1, (1, 6));
        let replaced = check(&g.units);
        assert!(g.units.reach_edits(bulk, replaced).is_none());
    }
}
