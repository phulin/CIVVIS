//! Replay eight turns of six-player combat on one worker.
//!
//!     cargo build --profile ci --example military_replay
//!     target/ci/examples/military_replay capture target/battles
//!     target/ci/examples/military_replay run target/battles siege
//!     target/ci/examples/military_replay run target/battles all target/before
//!
//!     target/ci/examples/military_replay --random capture target/random-starts
//!     target/ci/examples/military_replay --random run target/random-starts all
//!
//! --random uses a c6-sim-style random policy for major players and BasicAi
//! for NPCs. Random captures use a Small map (74x46,
//! Continents script) and c6-sim's six civilizations. Each engine generates
//! its own map. Run on existing saves to change only the replay policy.
//!
//! Capture once with the baseline. Point both builds at the same directory.
//! Pass a different last directory to each run to compare the final saves.
//! Board saves start with fresh AI controllers. Loading, controller creation
//! and writing the final saves are outside the reported simulation time.

#[path = "military_replay/scoped_random.rs"]
mod scoped_random;

use civvis::{
    ai::{AdvancedAi, Ai, BasicAi},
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

enum Controllers {
    Advanced(Vec<AdvancedAi>),
    Random {
        npcs: Vec<BasicAi>,
        stats: scoped_random::Stats,
    },
}

fn controllers(g: &mut Game, random: bool) -> Controllers {
    g.set_war_ledger(false);
    if random {
        g.set_fog_memory(false);
        Controllers::Random {
            npcs: BasicAi::fleet(g),
            stats: Default::default(),
        }
    } else {
        let ais = AdvancedAi::fleet(g);
        g.set_fog_memory(ais.iter().any(Ai::uses_player_observation));
        Controllers::Advanced(ais)
    }
}

// As in run_game_observed, keep city yields across seats within each turn.
// Leave the original turn limit in place so planning sees the same horizon.
fn play_to(g: &mut Game, ais: &mut Controllers, end: u32) {
    while g.turn < end {
        let turn = g.turn;
        g.keep_rival_yields(true);
        g.keep_own_yields(true);
        while g.turn == turn {
            assert!(g.winner.is_none(), "game ended before turn {end}");
            let pid = g.current;
            match ais {
                Controllers::Advanced(fleet) => fleet[pid].take_turn(g, pid),
                Controllers::Random { stats, .. } if g.players[pid].is_major() => {
                    scoped_random::take_turn(g, pid, stats)
                }
                Controllers::Random { npcs, .. } => npcs[pid].take_turn(g, pid),
            }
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

fn capture(dir: &Path, random: bool) {
    let size = MapSize::for_players(6);
    let (script, topology) = if random {
        (MapScript::Continents, MapTopology::Flat)
    } else {
        (MapScript::TeninsBall, MapTopology::Planet)
    };
    let (w, h) = size.dimensions(topology);
    let mut cases = BATTLES.to_vec();
    cases.sort_by_key(|&(_, seed, turn)| (seed, turn));
    for group in cases.chunk_by(|a, b| a.1 == b.1) {
        let mut opts = GameOptions::new(6, w, h, group[0].1, 200, size.default_city_states);
        opts.map_script = script;
        opts.map_topology = topology;
        if random {
            opts.civs = [
                "America",
                "Arabia",
                "Australia",
                "Aztec",
                "Babylon",
                "Brazil",
            ]
            .map(str::to_owned)
            .to_vec();
        }
        opts.turn_structure = TurnStructure::Sequential;
        let mut g = Game::new_with(opts);
        let mut ais = controllers(&mut g, random);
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
    let random = args.first().is_some_and(|arg| arg == "--random");
    let args = &args[usize::from(random)..];
    if let [mode, dir] = args {
        if mode == "capture" {
            return capture(Path::new(dir), random);
        }
    }
    if !(3..=4).contains(&args.len()) || args[0] != "run" {
        eprintln!("Use [--random] capture DIR or [--random] run DIR CASE [FINAL_DIR]");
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
        let mut ais = controllers(&mut g, random);
        let start = (blows(&g), g.chronicle.siege.blows);
        let major_cities = g
            .cities
            .values()
            .filter(|c| g.players[c.owner].is_major())
            .count();
        let major_units = g
            .units
            .values()
            .filter(|u| g.players[u.owner].is_major())
            .count();
        let clock = Instant::now();
        play_to(&mut g, &mut ais, turn + 8);
        let elapsed = clock.elapsed();
        println!(
            "{name} seed {seed} turns {turn}–{} {elapsed:.2?}  {} major blows  {} city attacks",
            g.turn - 1,
            blows(&g) - start.0,
            g.chronicle.siege.blows - start.1
        );
        if let Controllers::Random { stats, .. } = ais {
            println!(
                "  Majors started with {major_cities} cities and {major_units} units. {stats:?}"
            );
        }
        if let Some(dir) = args.get(3) {
            save(&g, Path::new(dir), name);
        }
        ran = true;
    }
    assert!(ran, "Choose all or a case from {BATTLES:?}");
}
