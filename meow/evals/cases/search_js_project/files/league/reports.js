const reportLine = (name, score) => `${name.padEnd(20)}${String(score).padStart(5)}`;

function report(players) {
  return players.map((p) => reportLine(p.name, p.score)).join("\n");
}

module.exports = { reportLine, report };
