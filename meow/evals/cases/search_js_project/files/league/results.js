function podium(entries) {
  return [...entries].sort((a, b) => b - a).slice(0, 3);
}

module.exports = { podium };
