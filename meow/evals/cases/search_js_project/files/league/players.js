function newPlayer(name) {
  return { name, score: 0 };
}

function addPoints(player, points) {
  player.score += points;
  return player;
}

module.exports = { newPlayer, addPoints };
