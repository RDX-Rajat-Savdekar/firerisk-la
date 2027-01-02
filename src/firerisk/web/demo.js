// "Watch the demo": plays the January 2025 windstorm and opens every tab.
import { swarm } from "./rdx-swarm.js";
import { byText, showcase } from "./rdx-tour.js";
import { startStats } from "./rdx-stats.js";

startStats("firerisk");

const tab = (name, say, after = 2000) => ({ say, target: `#mode-${name}`, do: "click", after });

document.querySelector("#watch-demo").addEventListener("click", async () => {
  await swarm(["aside h1", ".sub", "#watch-demo", "#modes button", ".pick", "#hour-meaning", "#map", "#legend", "#timebar", "#play", "#time"]);
  await showcase([
  { say: "Los Angeles County in 1 km squares, in the days of the January 2025 fires." },
  tab("hours", "First, the weather forecast, hour by hour.", 1500),
  { say: "Darker means weather in which fire spreads faster. Watch the windstorm arrive.", target: "#play", do: "click", after: 6500 },
  { say: "Stop it there.", target: "#play", do: "click", wait: 600 },
  tab("data", "Every day of the year has its weather, its land, and the fire that satellites saw."),
  { say: "For example, what grows there and could burn.", target: 'input[value="fuel_model_mode"]', do: "click", after: 2500 },
  tab("spread", "This compares a simulated fire with what satellites saw. The shades show how many runs agree.", 3000),
  { say: "The table shows how often it was right, next to a plain circle. The gap is small, and the page says so.", target: "#tests" },
  tab("scorecard", "The scorecard tests the predictions on days they had never seen.", 1500),
  { say: "Here is one tested day, January 8, on the map.", target: byText("#scorecard-panel button", "on map"), do: "click", after: 2800 },
  tab("wui", "And this shows where houses meet wild land.", 1500),
  { say: "Orange is the edge between the two.", target: byText("#wui-panel button", "on map"), do: "click", after: 2800 },
  { say: "That is the tour. Click any square on the map to read it.", target: "#mode-hours", do: "click" },
]);
});
