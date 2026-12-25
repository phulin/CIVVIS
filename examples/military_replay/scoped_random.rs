//! Benchmark analogue of c6-sim's RandomPolicy. Keep the simulation's legal
//! orders and group them by decision, then by the affected unit, city or peer.
//! EndTurn competes with whole groups, regardless of how many moves they offer.

use civvis::{
    game::{Action, ActionFamilies as F, Game, Item},
    rng::Rng,
};
use std::collections::BTreeMap;

const BUDGET: usize = 48;

#[derive(Default, Debug)]
pub(super) struct Stats {
    orders: usize,
    production: usize,
    diplomacy: usize,
    government: usize,
    moves: usize,
    disbands: usize,
    rejected: usize,
    budget_hits: usize,
}

pub(super) fn take_turn(g: &mut Game, pid: usize, stats: &mut Stats) {
    // Replay a saved turn without needing to save a separate policy RNG.
    let mut rng = Rng::new(g.seed ^ (u64::from(g.turn) << 32) ^ ((pid as u64 + 1) << 16));
    let mut used = Vec::new();
    g.with_deferred_visibility(|g| {
        while g.winner.is_none() && g.current == pid {
            let action = choose(g, pid, &used, &mut rng);
            if action == Action::EndTurn {
                stats.budget_hits += usize::from(used.len() >= BUDGET);
                g.apply(pid, &action).unwrap();
                break;
            }
            if g.apply(pid, &action).is_ok() {
                stats.orders += 1;
                match classify(&action).0 {
                    Group::Diplomacy => stats.diplomacy += 1,
                    Group::Government | Group::Policy => stats.government += 1,
                    _ => {}
                }
                stats.production += usize::from(matches!(action, Action::Produce { .. }));
                stats.moves += usize::from(matches!(
                    action,
                    Action::Move { .. } | Action::MoveTo { .. }
                ));
                stats.disbands += usize::from(matches!(action, Action::DisbandUnit { .. }));
            } else {
                stats.rejected += 1;
            }
            used.push(action);
        }
    });
}

#[derive(Clone, Copy, Eq, Ord, PartialEq, PartialOrd)]
enum Group {
    Capture,
    Policy,
    Research,
    Civic,
    Production(u32),
    Congress,
    Dedication,
    Recruitment,
    Founding,
    Orders,
    Workers,
    CityEconomy,
    Navigation,
    Attack,
    Promotion,
    Upgrade,
    Tactics,
    Defense,
    Government,
    End,
    Culture,
    Air,
    Religion,
    Diplomacy,
    Espionage,
    Trade,
    Purchase,
}

// Scope IDs are local to a group. Deals and peers can have the same
// numeric ID, and a city can offer purchases in several categories.
#[derive(Clone, Copy, Eq, Ord, PartialEq, PartialOrd)]
enum Scope {
    Id(u32),
    Deal(u32),
    Session,
    Governors,
    Purchase(u32, u8, bool),
}

type Scopes = BTreeMap<Scope, Vec<Action>>;
type Menu = BTreeMap<Group, Scopes>;

fn sample<T>(choices: &mut BTreeMap<impl Ord + Copy, T>, rng: &mut Rng) -> T {
    let key = *choices.keys().nth(rng.below(choices.len())).unwrap();
    choices.remove(&key).unwrap()
}

fn draw(mut scopes: Scopes, rng: &mut Rng) -> Action {
    let mut actions = sample(&mut scopes, rng);
    actions.swap_remove(rng.below(actions.len()))
}

fn production_category(item: &Item) -> u32 {
    match item {
        Item::Unit { .. } | Item::Formation { .. } => 0,
        Item::Building { .. } => 1,
        Item::District { .. } => 2,
        Item::Wonder { .. } => 3,
        Item::Repair { .. } => 4,
        Item::Project { .. } | Item::Product { .. } => 5,
    }
}

fn classify(action: &Action) -> (Group, Scope) {
    use Action::*;
    use Scope::Id;
    match *action {
        KeepCity { city } | RazeCity { city } | LiberateCity { city } | RestoreCity { city } => {
            (Group::Capture, Id(city))
        }
        SlotPolicy { .. } => (Group::Policy, Id(0)),
        Research { .. } => (Group::Research, Id(0)),
        Civic { .. } => (Group::Civic, Id(0)),
        Produce { city, ref item } => (Group::Production(city), Id(production_category(item))),
        CongressVote { .. } => (Group::Congress, Id(0)),
        CallSpecialSession { .. } => (Group::Diplomacy, Scope::Session),
        ChooseDedication { .. } => (Group::Dedication, Id(0)),
        RecruitGreatPerson { .. } => (Group::Recruitment, Id(0)),
        FoundCity { unit } => (Group::Founding, Id(unit)),
        Fortify { unit } | DisbandUnit { unit } => (Group::Orders, Id(unit)),
        Improve { unit, .. }
        | ImproveBeside { unit, .. }
        | RepairImprovement { unit }
        | ClearContamination { unit, .. }
        | ContributeProject { unit, .. }
        | ContributeDistrict { unit, .. }
        | BuildRailroad { unit, .. } => (Group::Workers, Id(unit)),
        BuyPlot { city, .. } => (Group::CityEconomy, Id(city)),
        Move { unit, .. } | MoveTo { unit, .. } | Swap { unit, .. } => {
            (Group::Navigation, Id(unit))
        }
        Attack { unit, .. } | Ranged { unit, .. } | PriorityTarget { unit, .. } => {
            (Group::Attack, Id(unit))
        }
        Promote { unit, .. } => (Group::Promotion, Id(unit)),
        Upgrade { unit, .. } | UpgradeUnit { unit, .. } => (Group::Upgrade, Id(unit)),
        Pillage { unit }
        | CoastalRaid { unit, .. }
        | CombineUnits { unit, .. }
        | LinkUnits { unit, .. }
        | UnlinkUnits { unit }
        | PlunderTradeRoute { unit } => (Group::Tactics, Id(unit)),
        CityStrike { city, .. }
        | EncampmentStrike { city, .. }
        | DistrictStrike { city, .. }
        | WmdStrike { city, .. } => (Group::Defense, Id(city)),
        Government { .. } | UnslotPolicy { .. } => (Group::Government, Id(0)),
        EndTurn => (Group::End, Id(0)),
        PerformConcert { unit, .. } => (Group::Culture, Id(unit)),
        PatronizeGreatPerson { .. }
        | FoundCorporation { .. }
        | MoveProduct { .. }
        | ChooseSecretSociety { .. } => (Group::Culture, Id(0)),
        AirRebase { unit, .. }
        | AirStrike { unit, .. }
        | AirPillage { unit, .. }
        | AirPatrol { unit, .. } => (Group::Air, Id(unit)),
        AimMassDriver { .. } | MassDriverStrike { .. } => (Group::Defense, Id(0)),
        Spread { unit, .. }
        | TheologicalAttack { unit, .. }
        | CondemnHeretic { unit, .. }
        | HealReligious { unit, .. }
        | RemoveHeresy { unit, .. }
        | LaunchInquisition { unit }
        | EvangelizeBelief { unit, .. }
        | ConvertBarbarians { unit } => (Group::Religion, Id(unit)),
        FoundReligion { .. } | ChoosePantheon { .. } => (Group::Religion, Id(0)),
        AssignSpy { spy, .. } | SpyMission { spy, .. } | PromoteSpy { spy, .. } => {
            (Group::Espionage, Id(spy))
        }
        TradeRoute { unit, .. } | TransferTrader { unit, .. } => (Group::Trade, Id(unit)),
        Buy {
            city, ref currency, ..
        } => (
            Group::Purchase,
            Scope::Purchase(city, 0, currency == "faith"),
        ),
        BuyBuilding {
            city, ref currency, ..
        } => (
            Group::Purchase,
            Scope::Purchase(city, 1, currency == "faith"),
        ),
        BuyDistrict {
            city, ref currency, ..
        } => (
            Group::Purchase,
            Scope::Purchase(city, 2, currency == "faith"),
        ),
        DeclareWar { player }
        | DeclareWarWithCasusBelli { player, .. }
        | MakePeace { player }
        | Denounce { player }
        | SendDelegation { player }
        | SendEmbassy { player }
        | ProposeDefensivePact { player }
        | ProposeJointWar { player, .. }
        | RequestPromise { player, .. }
        | DemandGold { player, .. }
        | ProposeDeal { player, .. }
        | Trade { player, .. }
        | SendEnvoy { player }
        | LevyMilitary { player } => (Group::Diplomacy, Id(player as u32)),
        AcceptDeal { deal } | RejectDeal { deal } => (Group::Diplomacy, Scope::Deal(deal)),
        AppointGovernor { .. }
        | AssignGovernor { .. }
        | ReassignGovernor { .. }
        | PromoteGovernor { .. } => (Group::Diplomacy, Scope::Governors),
    }
}

fn insert(menu: &mut Menu, action: Action) {
    let (group, scope) = classify(&action);
    menu.entry(group)
        .or_default()
        .entry(scope)
        .or_default()
        .push(action);
}

fn choose(g: &Game, pid: usize, used: &[Action], rng: &mut Rng) -> Action {
    use Action::*;
    let p = &g.players[pid];
    let cities = g.player_city_ids(pid);
    let needs_deals = p.dedication_choices > 0 || g.congress.is_some();
    let mut families = F::CORE | F::EMPIRE | F::UNITS | F::FORMATIONS;
    if needs_deals {
        families = families | F::DEALS;
    }
    let mut required = Menu::new();
    let mut optional = Menu::new();
    for a in g.legal_actions_within(pid, families) {
        if used.contains(&a) {
            continue;
        }
        match a {
            Research { .. } if cities.is_empty() || p.research.is_some() => continue,
            Civic { .. } if cities.is_empty() || p.civic.is_some() => continue,
            KeepCity { .. }
            | RazeCity { .. }
            | LiberateCity { .. }
            | RestoreCity { .. }
            | SlotPolicy { .. }
            | Research { .. }
            | Civic { .. }
            | CongressVote { .. }
            | ChooseDedication { .. }
            | RecruitGreatPerson { .. } => insert(&mut required, a),
            _ => insert(&mut optional, a),
        }
    }
    for priority in [Group::Capture, Group::Policy] {
        if let Some(scopes) = required.remove(&priority) {
            return draw(scopes, rng);
        }
    }
    for city in cities {
        if g.cities[&city].queue.is_empty() {
            for item in g.producible_items(pid, city) {
                let a = Produce { city, item };
                if !used.contains(&a) {
                    insert(&mut required, a);
                }
            }
        }
    }
    if !required.is_empty() {
        return draw(sample(&mut required, rng), rng);
    }
    if used.len() >= BUDGET {
        return EndTurn;
    }
    if let Some(founders) = optional.remove(&Group::Founding) {
        return draw(founders, rng);
    }
    // CIVVIS accepts Delete but omits it from the general AI menu.
    for unit in g.player_unit_ids(pid) {
        let a = DisbandUnit { unit };
        if g.units[&unit].hp >= 100 && !used.contains(&a) {
            insert(&mut optional, a);
        }
    }

    // Defer valuing treaties and city purchases until their group is drawn.
    // Empty groups are discarded, so each nonempty group has equal odds.
    let mut groups: Vec<_> = optional.keys().copied().collect();
    for group in [Group::Diplomacy, Group::CityEconomy, Group::Purchase] {
        if !optional.contains_key(&group) {
            groups.push(group);
        }
    }
    let mut purchases_loaded = false;
    while !groups.is_empty() {
        let group = groups.swap_remove(rng.below(groups.len()));
        let extra = match group {
            Group::Diplomacy if needs_deals => Some(F::DIPLOMACY),
            Group::Diplomacy => Some(F::DIPLOMACY | F::DEALS),
            Group::CityEconomy | Group::Purchase if !purchases_loaded => {
                purchases_loaded = true;
                Some(F::PURCHASES)
            }
            _ => None,
        };
        if let Some(extra) = extra {
            for a in g.legal_actions_within(pid, extra) {
                if !matches!(a, Produce { .. } | EndTurn) && !used.contains(&a) {
                    insert(&mut optional, a);
                }
            }
        }
        if let Some(scopes) = optional.remove(&group) {
            return draw(scopes, rng);
        }
    }
    EndTurn
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn many_destinations_do_not_give_a_unit_more_chances() {
        let mut menu = Menu::new();
        for other in 10..20 {
            insert(&mut menu, Action::Swap { unit: 1, other });
        }
        insert(&mut menu, Action::Swap { unit: 2, other: 20 });
        insert(&mut menu, Action::EndTurn);
        assert_eq!(menu.len(), 2);
        let moves = &menu[&Group::Navigation];
        assert_eq!(moves.len(), 2);
        assert_eq!(moves[&Scope::Id(1)].len(), 10);
        assert_eq!(moves[&Scope::Id(2)].len(), 1);
    }

    #[test]
    fn founds_and_fills_idle_choices_before_optional_orders() {
        let mut g = Game::new(2, 44, 26, 12, 200, 0);
        let pid = g.current;
        let mut rng = Rng::new(3);
        let mut used = Vec::new();
        loop {
            let action = choose(&g, pid, &used, &mut rng);
            assert!(!used.contains(&action));
            match action {
                Action::FoundCity { .. } | Action::SlotPolicy { .. } => {}
                Action::Produce { city, .. } => assert!(g.cities[&city].queue.is_empty()),
                Action::Research { .. } => assert!(g.players[pid].research.is_none()),
                Action::Civic { .. } => assert!(g.players[pid].civic.is_none()),
                _ => break,
            }
            g.apply(pid, &action).unwrap();
            used.push(action);
        }
        let cities = g.player_city_ids(pid);
        assert_eq!(cities.len(), 1);
        assert!(!g.cities[&cities[0]].queue.is_empty());
        assert!(g.players[pid].research.is_some() && g.players[pid].civic.is_some());
        let mut ends = 0;
        for _ in 0..64 {
            let action = choose(&g, pid, &used, &mut rng);
            assert!(!matches!(
                action,
                Action::Produce { .. } | Action::Civic { .. } | Action::Research { .. }
            ));
            ends += usize::from(action == Action::EndTurn);
        }
        assert!((1..64).contains(&ends));
        assert_eq!(
            choose(&g, pid, &vec![Action::EndTurn; BUDGET], &mut rng),
            Action::EndTurn
        );
    }
}
