#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <memory>
#include <string>
#include <vector>

#include "ArenaTopology.hpp"
#include "CppBotAgent.hpp"
#include "DynamicState.hpp"
#include "FastSimulator.hpp"
#include "ISearchStrategy.hpp"

namespace py = pybind11;

PYBIND11_MODULE(beat_bomberman_cpp, m) {
    m.doc() = "BeatBomberman C++17 high-performance AI core (Flyweight ArenaTopology + 4-tier ISearchStrategy + RAII CppBotAgent)";

    py::enum_<beatbot::DifficultyLevel>(m, "DifficultyLevel")
        .value("EASY", beatbot::DifficultyLevel::Easy)
        .value("NORMAL", beatbot::DifficultyLevel::Normal)
        .value("HARD", beatbot::DifficultyLevel::Hard)
        .value("MASTER", beatbot::DifficultyLevel::Master)
        .export_values();

    m.def("parse_difficulty", &beatbot::parse_difficulty, py::arg("name"));
    m.def("difficulty_to_string", &beatbot::difficulty_to_string, py::arg("level"));

    py::class_<beatbot::ArenaTopology, std::shared_ptr<beatbot::ArenaTopology>>(m, "ArenaTopology")
        .def(
            py::init<
                int, int, int, int, int, int, int, int, int, int,
                const std::vector<std::string>&
            >(),
            py::arg("width"),
            py::arg("height"),
            py::arg("player_count"),
            py::arg("max_turns"),
            py::arg("bomb_fuse"),
            py::arg("bomb_range"),
            py::arg("bomb_capacity"),
            py::arg("flame_duration"),
            py::arg("first_shrink_turn"),
            py::arg("shrink_interval"),
            py::arg("permanent_wall_rows") = std::vector<std::string>{}
        )
        .def_readonly("width", &beatbot::ArenaTopology::width)
        .def_readonly("height", &beatbot::ArenaTopology::height)
        .def_readonly("player_count", &beatbot::ArenaTopology::player_count)
        .def_readonly("max_turns", &beatbot::ArenaTopology::max_turns)
        .def_readonly("extinction_turn", &beatbot::ArenaTopology::extinction_turn)
        .def("is_shrink_wall", &beatbot::ArenaTopology::is_shrink_wall, py::arg("x"), py::arg("y"), py::arg("turn"));

    py::class_<beatbot::PlayerInfo>(m, "PlayerInfo")
        .def(
            py::init([](int id, int x, int y, bool alive, double kill_share) {
                return beatbot::PlayerInfo{id, x, y, alive, kill_share};
            }),
            py::arg("id"),
            py::arg("x"),
            py::arg("y"),
            py::arg("alive"),
            py::arg("kill_share") = 0.0
        )
        .def_readwrite("id", &beatbot::PlayerInfo::id)
        .def_readwrite("x", &beatbot::PlayerInfo::x)
        .def_readwrite("y", &beatbot::PlayerInfo::y)
        .def_readwrite("alive", &beatbot::PlayerInfo::alive)
        .def_readwrite("kill_share", &beatbot::PlayerInfo::kill_share);

    py::class_<beatbot::BombInfo>(m, "BombInfo")
        .def(
            py::init([](int owner, int x, int y, int explode_at) {
                return beatbot::BombInfo{owner, x, y, explode_at};
            }),
            py::arg("owner"),
            py::arg("x"),
            py::arg("y"),
            py::arg("explode_at")
        )
        .def_readwrite("owner", &beatbot::BombInfo::owner)
        .def_readwrite("x", &beatbot::BombInfo::x)
        .def_readwrite("y", &beatbot::BombInfo::y)
        .def_readwrite("explode_at", &beatbot::BombInfo::explode_at);

    py::class_<beatbot::FlameInfo>(m, "FlameInfo")
        .def(
            py::init([](int x, int y, int owner, int last_lethal_turn) {
                return beatbot::FlameInfo{x, y, owner, last_lethal_turn};
            }),
            py::arg("x"),
            py::arg("y"),
            py::arg("owner"),
            py::arg("last_lethal_turn")
        )
        .def_readwrite("x", &beatbot::FlameInfo::x)
        .def_readwrite("y", &beatbot::FlameInfo::y)
        .def_readwrite("owner", &beatbot::FlameInfo::owner)
        .def_readwrite("last_lethal_turn", &beatbot::FlameInfo::last_lethal_turn);

    py::class_<beatbot::DynamicState>(m, "DynamicState")
        .def(py::init<>())
        .def_readwrite("turn", &beatbot::DynamicState::turn)
        .def_readwrite("crates_grid", &beatbot::DynamicState::crates_grid)
        .def_readwrite("players", &beatbot::DynamicState::players)
        .def_readwrite("bombs", &beatbot::DynamicState::bombs)
        .def_readwrite("flames", &beatbot::DynamicState::flames);

    py::class_<beatbot::CppBotAgent>(m, "CppBotAgent")
        .def(
            py::init([](int agent_id, std::shared_ptr<beatbot::ArenaTopology> topo, beatbot::DifficultyLevel diff, uint64_t seed) {
                return std::make_unique<beatbot::CppBotAgent>(
                    agent_id, std::move(topo), diff, seed
                );
            }),
            py::arg("agent_id"),
            py::arg("topology"),
            py::arg("difficulty") = beatbot::DifficultyLevel::Normal,
            py::arg("seed") = 0
        )
        .def(
            py::init([](int agent_id, std::shared_ptr<beatbot::ArenaTopology> topo, const std::string& diff, uint64_t seed) {
                return std::make_unique<beatbot::CppBotAgent>(
                    agent_id, std::move(topo), beatbot::parse_difficulty(diff), seed
                );
            }),
            py::arg("agent_id"),
            py::arg("topology"),
            py::arg("difficulty") = "normal",
            py::arg("seed") = 0
        )
        .def(
            "start_async_search",
            &beatbot::CppBotAgent::start_async_search,
            py::arg("snapshot"),
            py::call_guard<py::gil_scoped_release>()
        )
        .def(
            "stop_and_get_best_action",
            &beatbot::CppBotAgent::stop_and_get_best_action,
            py::call_guard<py::gil_scoped_release>()
        )
        .def(
            "compute_action_sync",
            &beatbot::CppBotAgent::compute_action_sync,
            py::arg("snapshot"),
            py::arg("budget_ms") = 0,
            py::call_guard<py::gil_scoped_release>()
        )
        .def(
            "set_difficulty",
            [](beatbot::CppBotAgent& self, const std::string& diff) {
                self.set_difficulty(beatbot::parse_difficulty(diff));
            },
            py::arg("difficulty")
        )
        .def_property_readonly("agent_id", &beatbot::CppBotAgent::agent_id)
        .def_property_readonly("difficulty", &beatbot::CppBotAgent::difficulty)
        .def_property_readonly("strategy_name", &beatbot::CppBotAgent::strategy_name);

    // Expose FastSimulator forecast helper for exact rule-parity verification in pytest
    m.def(
        "forecast_safe_grids",
        [](const beatbot::ArenaTopology& topo, const beatbot::DynamicState& state, int horizon) {
            beatbot::TurnContext ctx;
            ctx.build(topo, state, 0);
            beatbot::Forecast f;
            f.simulate(ctx, ctx.bombs, horizon, false);
            std::vector<std::vector<uint8_t>> out;
            out.reserve(f.horizon);
            for (int k = 0; k < f.horizon; ++k) {
                out.emplace_back(f.safe[k].begin(), f.safe[k].begin() + topo.cells);
            }
            return out;
        },
        py::arg("topology"),
        py::arg("state"),
        py::arg("horizon") = 8,
        py::call_guard<py::gil_scoped_release>()
    );
}
