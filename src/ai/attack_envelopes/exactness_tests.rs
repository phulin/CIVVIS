use super::*;
use crate::game::{Action, Game};

/// Seat 0 at war with seat 1, a seat-1 warrior in sight of a seat-0 warrior.
fn board() -> (Game, u32, u32) {
    let mut g = Game::new_full(2, 24, 16, 5_152, 300, 0, false);
    for uid in g.units.keys().copied().collect::<Vec<_>>() {
        g.remove_unit(uid);
    }
    g.cities.clear();
    for tile in g.map.tiles.values_mut() {
        tile.terrain = crate::name!("grassland");
        tile.feature = None;
        tile.hills = false;
        tile.owner_city = None;
    }
    g.record_contact(0, 1);
    g.apply(0, &Action::DeclareWar { player: 1 }).unwrap();
    let positions: Vec<Pos> = g.map.tiles.keys().copied().collect();
    let centre = positions[positions.len() / 2];
    let enemy = g.spawn_test_unit("warrior", 1, centre);
    let near = g.nbrs(centre).into_iter().nth(2).unwrap();
    let ours = g.spawn_test_unit("warrior", 0, g.nbrs(near).into_iter().nth(2).unwrap());
    (g, enemy, ours)
}

/// The outer table is handed back whole on a key hit, so its key moves with
/// every input the per-enemy delta and stamp track.
#[test]
fn the_outer_key_moves_with_the_lock_the_link_the_patrol_the_seat_and_the_wars() {
    let (g, enemy, ours) = board();
    let key = |g: &Game| BasicAi::attack_envelope_fingerprint(g, None);
    let before = key(&g);
    type Edit = (&'static str, fn(&mut Game, u32, u32));
    let edits: [Edit; 7] = [
        ("started_turn_in_zoc", |g, e, _| {
            let u = g.units.get_mut(&e).unwrap();
            u.started_turn_in_zoc = !u.started_turn_in_zoc;
        }),
        ("acted", |g, e, _| {
            let u = g.units.get_mut(&e).unwrap();
            u.acted = !u.acted;
        }),
        ("moved", |g, e, _| {
            let u = g.units.get_mut(&e).unwrap();
            u.moved = !u.moved;
        }),
        ("linked_to", |g, e, o| {
            g.units.get_mut(&e).unwrap().linked_to = Some(o)
        }),
        ("air_patrol_pos", |g, e, _| {
            let u = g.units.get_mut(&e).unwrap();
            u.air_patrol = true;
            u.air_patrol_pos = Some((0, 0));
        }),
        ("current", |g, _, _| g.current = 1 - g.current),
        ("at_war", |g, _, _| {
            g.at_war.clear();
        }),
    ];
    for (field, edit) in edits {
        let mut board = g.clone();
        edit(&mut board, enemy, ours);
        assert_ne!(key(&board), before, "{field} must move the outer key");
    }
}

/// The per-enemy board lives one seat-turn: an enemy's reach reads its
/// owner's own state, which changes on its owner's turn and nowhere else.
#[test]
fn a_new_seat_turn_starts_the_store_over() {
    let (mut g, _, _) = board();
    let ai = BasicAi::new();
    assert!(
        ai.envelope_board_change(&g, Some(0)).touched.is_none(),
        "first ask"
    );
    assert_eq!(
        ai.envelope_board_change(&g, Some(0)).touched,
        Some(Vec::new())
    );
    g.current = 1 - g.current;
    assert!(
        ai.envelope_board_change(&g, Some(0)).touched.is_none(),
        "another seat's turn"
    );
}

/// An entry an ask did not read is dropped by any change that could have
/// reached it, so it cannot come back stale when its enemy is asked about
/// again.
#[test]
fn an_unread_entry_does_not_survive_a_change_that_reaches_it() {
    let (mut g, enemy, _) = board();
    let ai = BasicAi::new();
    let first = ai.enemy_attack_envelopes(&g, 0);
    assert!(first.iter().any(|(id, _)| *id == enemy));
    assert!(ai.enemy_envelope_cache.lock().unwrap().contains_key(&enemy));

    // Peace leaves the enemy out of the table (it is not read) and is a
    // whole-board change, so its entry must go.
    let at_war = g.at_war.clone();
    g.at_war.clear();
    let _ = ai.enemy_attack_envelopes(&g, 0);
    assert!(
        !ai.enemy_envelope_cache.lock().unwrap().contains_key(&enemy),
        "an entry nobody read through a whole-board change is dropped"
    );

    // Back at war, the enemy's reach is derived afresh and is what the board says.
    g.at_war = at_war;
    let again = ai.enemy_attack_envelopes(&g, 0);
    let reach = again
        .iter()
        .find(|(id, _)| *id == enemy)
        .map(|(_, reach)| std::sync::Arc::clone(reach))
        .expect("the enemy is back in the table");
    assert_eq!(*reach, EnvelopeReach::from_tiles(g.attack_reach(enemy)));
}

#[test]
fn a_new_answer_survives_the_change_that_invalidated_the_old_one() {
    let (mut g, enemy, _) = board();
    let ai = BasicAi::new();
    let cached = || std::sync::Arc::clone(&ai.enemy_envelope_cache.lock().unwrap()[&enemy].reach);
    ai.enemy_attack_envelopes(&g, 0);
    let before = cached();
    g.units.get_mut(&enemy).unwrap().moved = true;
    ai.enemy_attack_envelopes(&g, 0);
    let after = cached();
    assert!(!std::sync::Arc::ptr_eq(&before, &after));
    assert_eq!(*after, EnvelopeReach::from_tiles(g.attack_reach(enemy)));
    // Force the per-enemy cache to answer again with an empty delta.
    ai.enemy_attack_envelopes(&g, 1);
    ai.enemy_attack_envelopes(&g, 0);
    assert!(std::sync::Arc::ptr_eq(&after, &cached()));
}

#[test]
fn a_local_change_invalidates_an_unread_entry_before_it_returns() {
    let (mut g, enemy, _) = board();
    let ai = BasicAi::new();
    let centre = g.units[&enemy].pos;
    for change_tile in [false, true] {
        ai.enemy_attack_envelopes(&g, 0);
        assert!(ai.enemy_envelope_cache.lock().unwrap().contains_key(&enemy));
        if change_tile {
            g.map.tiles.get_mut(&centre).unwrap().hills = true;
        } else {
            g.units.get_mut(&enemy).unwrap().formation = 1;
        }
        // This unit belongs to the observer, so it won't be visited.
        ai.enemy_attack_envelopes(&g, 1);
        assert!(!ai.enemy_envelope_cache.lock().unwrap().contains_key(&enemy));
        ai.enemy_attack_envelopes(&g, 0);
        let store = ai.enemy_envelope_cache.lock().unwrap();
        assert_eq!(
            *store[&enemy].reach,
            EnvelopeReach::from_tiles(g.attack_reach(enemy))
        );
    }
    g.remove_unit(enemy);
    ai.enemy_attack_envelopes(&g, 1);
    assert!(!ai.enemy_envelope_cache.lock().unwrap().contains_key(&enemy));
}

/// Compare the point query with independent full envelopes, including
/// who deals the damage and in which order.
fn check_points(g: &Game, ours: u32) {
    let ai = BasicAi::new();
    let full = ai.enemy_attack_envelopes(g, 0);
    for &pos in g.map.tiles.keys() {
        let expected = BasicAi::attackers_at(pos, &full).collect::<Vec<_>>();
        let actual =
            BasicAi::holding_attackers(g, 0, pos, &ai.attack_bounds(g, 0)).collect::<Vec<_>>();
        assert_eq!(actual, expected, "attackers at {pos:?}");
        assert_eq!(
            ai.holding_damage(g, 0, ours, pos).to_bits(),
            BasicAi::evacuation_incoming_damage(g, 0, ours, pos, &full).to_bits(),
            "damage at {pos:?}"
        );
    }
}

#[test]
fn a_point_query_matches_the_full_table_across_the_seam_and_after_edits() {
    let (mut g, enemy, ours) = board();
    g.map.clear_rivers();
    for tile in g.map.tiles.values_mut() {
        tile.road = 0;
        tile.wonder = None;
    }
    let start = crate::hex::offset_to_axial(0, 8);
    g.relocate(enemy, start);
    g.spawn_test_unit("archer", 1, crate::hex::offset_to_axial(23, 7));
    g.spawn_test_unit("horseman", 1, crate::hex::offset_to_axial(2, 8));
    g.spawn_test_unit("catapult", 1, crate::hex::offset_to_axial(20, 8));
    check_points(&g, ours);
    let mut branch = g.clone();
    for col in 0..10 {
        let pos = crate::hex::offset_to_axial(col, 8);
        branch.map.tiles.get_mut(&pos).unwrap().road = 5;
    }
    assert_eq!(branch.attack_step_floor(), 0.25);
    assert_eq!(g.attack_step_floor(), 1.0);
    check_points(&branch, ours);
    branch.units.get_mut(&enemy).unwrap().zoc_stopped = true;
    branch.spawn_test_unit("warrior", 0, crate::hex::offset_to_axial(1, 8));
    check_points(&branch, ours);
    for tile in branch.map.tiles.values_mut() {
        tile.road = 0;
    }
    assert_eq!(branch.attack_step_floor(), 1.0);
    check_points(&branch, ours);
}

#[test]
fn control_changes_the_walk_to_a_firing_position_but_not_a_shot_from_it() {
    let (mut g, enemy, guard) = board();
    g.remove_unit(enemy);
    g.map.clear_rivers();
    for tile in g.map.tiles.values_mut() {
        tile.road = 0;
        tile.wonder = None;
    }
    let archer = g.spawn_test_unit("archer", 1, (2, 8));
    let ai = BasicAi::new();
    // From (2, 8) the target at (4, 8) is a direct shot. The farther
    // target requires a step east onto (3, 8), beside the guard.
    let mut old = None;
    for (pos, can_advance) in [((3, 9), false), ((9, 9), true), ((3, 9), false)] {
        g.relocate(guard, pos);
        let bounds = ai.attack_bounds(&g, 0);
        if let Some(previous) = old {
            assert!(std::sync::Arc::ptr_eq(&previous, &bounds));
        }
        let reach = g.attack_reach(archer);
        for (target, expected) in [((4, 8), true), ((5, 8), can_advance)] {
            assert_eq!(
                reach.contains(&target),
                expected,
                "guard {pos:?}, shot {target:?}"
            );
            assert_eq!(
                BasicAi::holding_attackers(&g, 0, target, &bounds).any(|u| u == archer),
                expected
            );
        }
        old = Some(bounds);
    }
}

#[test]
fn overlapping_counts_follow_movement_removal_and_peace() {
    let (mut g, enemy, _) = board();
    g.relocate(enemy, (2, 8));
    let moved = g.spawn_test_unit("archer", 1, (2, 8));
    let ai = BasicAi::new();
    let first = ai.attack_bounds(&g, 0);
    let near = g.map.tiles.index_of((3, 8)).unwrap();
    assert_eq!(first.index.players[1].tiles[near], 2);
    let far = g.map.tiles.index_of((11, 8)).unwrap();
    g.relocate(moved, (12, 8));
    let second = ai.attack_bounds(&g, 0);
    assert_eq!(second.index.players[1].tiles[near], 1);
    assert_eq!(second.index.players[1].tiles[far], 1);
    assert_eq!(first.index.players[1].tiles[near], 2);
    g.remove_unit(moved);
    let third = ai.attack_bounds(&g, 0);
    assert_eq!(third.index.players[1].tiles[near], 1);
    assert!(!third.threatens(&g, (11, 8)));
    g.at_war.clear();
    let peace = ai.attack_bounds(&g, 0);
    assert!(peace.index.players[1].tiles.iter().all(|n| *n == 0));
    assert!(!peace.threatens(&g, (3, 8)));
}

#[test]
fn an_unchanged_player_shares_counts_and_a_change_of_owner_moves_them() {
    let (g, _, _) = board();
    let disk = |id, owner, origin| AttackBound {
        id,
        owner,
        origin,
        radius: 2,
    };
    let make = |prior: Option<&AttackBounds>, enemies: Vec<AttackBound>| AttackBounds {
        key: (g.turn, 0, 0),
        index: ThreatIndex::update(&g, prior, &enemies),
        enemies,
    };
    let a = disk(1, 0, (2, 8));
    let b = disk(2, 1, (2, 8));
    let both = make(None, vec![a, b]);
    let moved = make(Some(&both), vec![disk(1, 0, (9, 8)), b]);
    assert!(Arc::ptr_eq(
        &both.index.players[1].tiles,
        &moved.index.players[1].tiles
    ));
    let flipped = make(Some(&moved), vec![disk(1, 1, (9, 8)), b]);
    let all = make(
        Some(&flipped),
        vec![
            AttackBound {
                radius: i32::MAX,
                ..a
            },
            b,
        ],
    );
    let gone = make(Some(&all), vec![b]);
    for bounds in [&both, &moved, &flipped, &all, &gone] {
        for (i, tile) in g.map.tiles.values().enumerate() {
            for (owner, row) in bounds.index.players.iter().enumerate() {
                let expected = bounds
                    .enemies
                    .iter()
                    .filter(|u| u.owner == owner && g.wdist(u.origin, tile.pos) <= u.radius)
                    .count();
                let actual = row.everywhere + row.tiles.get(i).copied().unwrap_or(0);
                assert_eq!(
                    actual as usize, expected,
                    "player {owner} at {:?}",
                    tile.pos
                );
            }
        }
    }
}
