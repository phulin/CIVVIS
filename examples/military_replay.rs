//! Replay eight turns of six-player combat on one worker.
//!
//!     cargo build --profile ci --example military_replay
//!     target/ci/examples/military_replay capture target/battles
//!     target/ci/examples/military_replay run target/battles siege
//!     target/ci/examples/military_replay run target/battles all target/before
//!
//! Capture once with the baseline. Point both builds at the same directory.
//! Pass a different last directory to each run to compare the final saves.
//! Board saves start with fresh AI controllers. Loading, controller creation
//! and writing the final saves are outside the reported simulation time.

use civvis::{
    ai::{AdvancedAi, Ai},
    game::{Action, Game, GameOptions},
    protocol::{game_from_save, save_value},
    setup::{MapScript, MapSize, MapTopology, TurnStructure},
};
use std::{env, fs, path::Path, time::Instant};

const BATTLES: &[(&str, u64, u32)] = &[
    ("field", 12, 101),
    ("siege", 8, 85),
    ("capture", 9, 144),
    ("advance", 11, 179),
    ("mixed", 8, 132),
    ("late", 7, 192),
];

fn controllers(g: &mut Game) -> Vec<AdvancedAi> {
    let ais = AdvancedAi::fleet(g);
    g.set_fog_memory(ais.iter().any(Ai::uses_player_observation));
    g.set_war_ledger(false);
    ais
}

// As in run_game_observed, keep city yields across seats within each turn.
// Leave the original turn limit in place so planning sees the same horizon.
fn play_to(g: &mut Game, ais: &mut [AdvancedAi], end: u32) {
    while g.turn < end {
        let turn = g.turn;
        g.keep_rival_yields(true);
        g.keep_own_yields(true);
        while g.turn == turn {
            assert!(g.winner.is_none(), "game ended before turn {end}");
            let pid = g.current;
            ais[pid].take_turn(g, pid);
            if g.winner.is_none() && g.current == pid {
                g.apply(pid, &Action::EndTurn).unwrap();
            }
        }
        g.keep_own_yields(false);
        g.keep_rival_yields(false);
    }
    assert_eq!(g.turn, end);
}

fn save(g: &Game, dir: &Path, name: &str) {
    fs::create_dir_all(dir).unwrap();
    let path = dir.join(format!("{name}.json"));
    fs::write(path, serde_json::to_vec(&save_value(g).unwrap()).unwrap()).unwrap();
}

fn capture(dir: &Path) {
    let size = MapSize::for_players(6);
    let (w, h) = size.dimensions(MapTopology::Planet);
    let mut cases = BATTLES.to_vec();
    cases.sort_by_key(|&(_, seed, turn)| (seed, turn));
    for group in cases.chunk_by(|a, b| a.1 == b.1) {
        let mut opts = GameOptions::new(6, w, h, group[0].1, 200, size.default_city_states);
        opts.map_script = MapScript::TeninsBall;
        opts.map_topology = MapTopology::Planet;
        opts.turn_structure = TurnStructure::Sequential;
        let mut g = Game::new_with(opts);
        let mut ais = controllers(&mut g);
        for &(name, seed, turn) in group {
            play_to(&mut g, &mut ais, turn);
            save(&g, dir, name);
            println!("Captured {name} seed {seed} turn {turn}");
        }
    }
}

fn blows(g: &Game) -> u64 {
    (0..6)
        .map(|pid| {
            g.combat_ledger(pid).edge.struck_base[0]
                .iter()
                .map(|c| u64::from(c.blows))
                .sum::<u64>()
        })
        .sum()
}

fn main() {
    let args: Vec<_> = env::args().skip(1).collect();
    if let [mode, dir] = &args[..] {
        if mode == "capture" {
            return capture(Path::new(dir));
        }
    }
    if !(3..=4).contains(&args.len()) || args[0] != "run" {
        eprintln!("Use capture DIR or run DIR CASE [FINAL_DIR]");
        std::process::exit(2);
    }
    if let Some(dir) = args.get(3) {
        fs::create_dir_all(dir).unwrap();
        assert_ne!(
            fs::canonicalize(&args[1]).unwrap(),
            fs::canonicalize(dir).unwrap(),
            "use a separate directory for final saves"
        );
    }
    let mut ran = false;
    for &(name, seed, turn) in BATTLES {
        if args[2] != "all" && args[2] != name {
            continue;
        }
        let path = Path::new(&args[1]).join(format!("{name}.json"));
        let mut g =
            game_from_save(serde_json::from_slice(&fs::read(path).unwrap()).unwrap()).unwrap();
        assert_eq!((g.seed, g.turn), (seed, turn));
        let mut ais = controllers(&mut g);
        let start = (blows(&g), g.chronicle.siege.blows);
        let clock = Instant::now();
        play_to(&mut g, &mut ais, turn + 8);
        let elapsed = clock.elapsed();
        println!(
            "{name} seed {seed} turns {turn}–{} {elapsed:.2?}  {} major blows  {} city attacks",
            g.turn - 1,
            blows(&g) - start.0,
            g.chronicle.siege.blows - start.1
        );
        if let Some(dir) = args.get(3) {
            save(&g, Path::new(dir), name);
        }
        ran = true;
    }
    assert!(ran, "Choose all or a case from {BATTLES:?}");
}
