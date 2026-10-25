function nextMatch(start, days = 7) {
  const d = new Date(start);
  d.setDate(d.getDate() + days);
  return d;
}

function seasonLabel(today = new Date()) {
  return `${today.getFullYear()}/${today.getFullYear() + 1}`;
}

module.exports = { nextMatch, seasonLabel };
