// Scores: the highest score, the three highest scores and so on are shown on the scoreboard page.

function highestScoreName(players) {
  return players.reduce((best, p) => (p.score > best.score ? p : best)).name;
}

function countScoresAbove(scores, limit) {
  return scores.filter((score) => score > limit).length;
}

function threeHighestScoresLabel(scores) {
  // TODO: show the three highest scores here
  return "Top 3 coming soon";
}

module.exports = { highestScoreName, countScoresAbove, threeHighestScoresLabel };
