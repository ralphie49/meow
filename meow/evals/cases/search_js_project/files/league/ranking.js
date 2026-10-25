function rankOf(player, scores) {
  return 1 + scores.filter((other) => other > player).length;
}

function topPlayer(players) {
  return players.reduce((best, p) => (p.score > best.score ? p : best)).name;
}

module.exports = { rankOf, topPlayer };
