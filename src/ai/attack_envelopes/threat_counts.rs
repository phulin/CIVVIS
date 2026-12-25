//! Local attack candidates. Each origin belongs to one spatial bucket.
//! Each tile the planner asks about keeps just a count per hostile player.

use super::{Game, HostileBoundEntry as Bound, HostileBoundsCacheEntry, Pos};
use crate::world::Topology;
use std::{cell::RefCell, rc::Rc, sync::Arc};

const SIDE: usize = 6;
const VIEWERS: usize = 32;

thread_local! {
    // Each seat sees different units under fog. Keep the latest view beyond
    // eviction of speculative snapshots from the board cache.
    static VIEWS: RefCell<[Option<ThreatCounts>; VIEWERS]> =
        const { RefCell::new([const { None }; VIEWERS]) };
    static LAYOUT: RefCell<Option<Rc<Layout>>> = const { RefCell::new(None) };
}

/// Distances to two landmarks are coordinates without a seam. By the
/// triangle inequality, one step changes each coordinate by at most one.
/// This holds for globe pentagons and a wrapped cylinder alike.
struct Layout {
    slots: Arc<Vec<u32>>,
    topology: Topology,
    xy: Vec<(usize, usize)>,
    width: usize,
    height: usize,
}

impl Layout {
    fn matches(&self, g: &Game) -> bool {
        self.topology == g.map.topology && Arc::ptr_eq(&self.slots, g.map.tiles.slot_arc())
    }

    fn get(g: &Game) -> Rc<Self> {
        LAYOUT.with(|cell| {
            let mut layout = cell.borrow_mut();
            if let Some(existing) = layout.as_ref().filter(|l| l.matches(g)) {
                return Rc::clone(existing);
            }
            let tiles = g.map.tiles.values().as_slice();
            let distances = |p| {
                let row = g.map.sphere().and_then(|s| s.cached_row_to(p));
                tiles
                    .iter()
                    .map(|t| {
                        row.as_ref()
                            .and_then(|r| r.distance_from(t.pos))
                            .unwrap_or_else(|| g.wdist(t.pos, p)) as usize
                    })
                    .collect::<Vec<_>>()
            };
            let xs = distances(tiles[0].pos);
            let diameter = *xs.iter().max().unwrap();
            // Put the second landmark halfway across the board. An
            // antipode would simply give the first axis in reverse.
            let second = xs.iter().position(|&x| x == diameter / 2).unwrap_or(0);
            let ys = distances(tiles[second].pos);
            let built = Rc::new(Self {
                slots: Arc::clone(g.map.tiles.slot_arc()),
                topology: g.map.topology,
                width: diameter / SIDE + 1,
                height: ys.iter().max().unwrap() / SIDE + 1,
                xy: xs.into_iter().zip(ys).collect(),
            });
            *layout = Some(Rc::clone(&built));
            built
        })
    }

    fn bucket(&self, at: usize) -> usize {
        let (x, y) = self.xy[at];
        (y / SIDE) * self.width + x / SIDE
    }

    #[inline]
    fn around(&self, at: usize, radius: i32, mut visit: impl FnMut(usize) -> bool) {
        let (x, y) = self.xy[at];
        let r = radius as usize;
        let left = x.saturating_sub(r) / SIDE;
        let right = ((x + r) / SIDE).min(self.width - 1);
        for j in y.saturating_sub(r) / SIDE..=((y + r) / SIDE).min(self.height - 1) {
            for i in left..=right {
                if visit(j * self.width + i) {
                    return;
                }
            }
        }
    }
}

#[derive(Default)]
struct Bucket {
    origins: Vec<Bound>,
    watched: Vec<usize>,
}

pub(super) struct ThreatCounts {
    layout: Rc<Layout>,
    rows: Vec<Vec<u32>>,
    watched: Vec<bool>,
    buckets: Vec<Bucket>,
    farthest: i32,
    roster: Rc<Vec<Bound>>,
    matches: Vec<Bound>,
}

impl ThreatCounts {
    pub(super) fn query(
        g: &Game,
        entry: &HostileBoundsCacheEntry,
        center: Pos,
        margin: i32,
        wanted: &mut impl FnMut(&Bound) -> bool,
    ) -> Option<bool> {
        let tile = g.map.tiles.index_of(center)?;
        VIEWS.with(|cell| {
            let mut views = cell.borrow_mut();
            let slot = &mut views[entry.key.pid % VIEWERS];
            if !slot
                .as_ref()
                .is_some_and(|c| Rc::ptr_eq(&c.roster, &entry.units) && c.layout.matches(g))
            {
                if !g.map.is_whole()
                    || entry
                        .units
                        .iter()
                        .any(|u| g.map.tiles.index_of(u.origin).is_none())
                {
                    return None;
                }
                if !slot.as_ref().is_some_and(|c| c.layout.matches(g)) {
                    let layout = Layout::get(g);
                    *slot = Some(Self {
                        buckets: (0..layout.width * layout.height)
                            .map(|_| Bucket::default())
                            .collect(),
                        layout,
                        rows: Vec::new(),
                        watched: vec![false; g.map.tiles.len()],
                        roster: Rc::default(),
                        farthest: 0,
                        matches: Vec::new(),
                    });
                }
                slot.as_mut()?.advance(g, &entry.units);
            }
            let index = slot.as_mut()?;
            let recording = margin == 0 && !index.watched[tile];
            let mut left = if margin == 0 && !recording {
                index.count(entry.key.war_mask, tile)
            } else {
                u32::MAX
            };
            if left == 0 {
                return Some(false);
            }
            let row = g.map.sphere().and_then(|s| s.cached_row_to(center));
            index.matches.clear();
            index
                .layout
                .around(tile, index.farthest.saturating_add(margin), |i| {
                    for u in &index.buckets[i].origins {
                        let limit = u.bound.saturating_add(margin);
                        let distance = row
                            .as_ref()
                            .and_then(|r| r.distance_from(u.origin))
                            .unwrap_or_else(|| g.wdist_capped(u.origin, center, limit));
                        if distance <= limit {
                            index.matches.push(*u);
                            left -= 1;
                            if left == 0 {
                                return true;
                            }
                        }
                    }
                    false
                });
            if recording {
                index.watched[tile] = true;
                index.buckets[index.layout.bucket(tile)].watched.push(tile);
                for u in &index.matches {
                    index.rows[u.owner as usize][tile] += 1;
                }
            }
            // Preserve damage summation order across bucket boundaries.
            index.matches.sort_unstable_by_key(|u| u.uid);
            Some(index.matches.iter().any(wanted))
        })
    }

    fn advance(&mut self, g: &Game, current: &Rc<Vec<Bound>>) {
        let previous = std::mem::replace(&mut self.roster, Rc::clone(current));
        let mut old = previous.iter().peekable();
        self.farthest = 0;
        for new in current.iter() {
            self.farthest = self.farthest.max(new.bound);
            while let Some(gone) = old.next_if(|u| u.uid < new.uid) {
                self.change(g, gone, false);
            }
            if let Some(before) = old.next_if(|u| u.uid == new.uid) {
                if before == new {
                    continue;
                }
                self.change(g, before, false);
            }
            self.change(g, new, true);
        }
        for gone in old {
            self.change(g, gone, false);
        }
    }

    fn change(&mut self, g: &Game, unit: &Bound, add: bool) {
        let at = g.map.tiles.index_of(unit.origin).unwrap();
        let origins = &mut self.buckets[self.layout.bucket(at)].origins;
        if add {
            origins.push(*unit);
        } else {
            let i = origins.iter().position(|u| u.uid == unit.uid).unwrap();
            origins.swap_remove(i);
        }
        let owner = unit.owner as usize;
        if self.rows.len() <= owner {
            self.rows.resize_with(owner + 1, Vec::new);
        }
        let row = &mut self.rows[owner];
        if row.is_empty() {
            row.resize(g.map.tiles.len(), 0);
        }
        let tiles = g.map.tiles.values().as_slice();
        // Only update materialized counts near the old or new origin.
        self.layout.around(at, unit.bound, |i| {
            for &tile in &self.buckets[i].watched {
                if g.wdist_capped(unit.origin, tiles[tile].pos, unit.bound) <= unit.bound {
                    if add {
                        row[tile] += 1;
                    } else {
                        row[tile] -= 1;
                    }
                }
            }
            false
        });
    }

    fn count(&self, mut enemies: u64, tile: usize) -> u32 {
        let mut n = 0;
        while enemies != 0 {
            let owner = enemies.trailing_zeros() as usize;
            enemies &= enemies - 1;
            if let Some(row) = self.rows.get(owner) {
                n += row.get(tile).copied().unwrap_or(0);
            }
        }
        n
    }
}
