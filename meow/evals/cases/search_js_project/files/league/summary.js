/** Average of the scores, plus the lowest and the highest. */
function scoreSummary(scores) {
  const sum = scores.reduce((a, b) => a + b, 0);
  return { mean: sum / scores.length, low: Math.min(...scores), high: Math.max(...scores) };
}

function scoresInOrder(scores) {
  return [...scores].sort((a, b) => a - b);
}

module.exports = { scoreSummary, scoresInOrder };
