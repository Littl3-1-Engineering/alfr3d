-- Migration 022: Auth + RBAC -- refresh_tokens table
--
-- Opaque JWT refresh tokens (access tokens are stateless and never stored). Only a SHA-256 hash
-- of the token is stored, never the raw value, so a DB read alone can't be replayed.
-- See todo/todo_auth_rbac.md.

CREATE TABLE `refresh_tokens` (
  `id` INTEGER UNIQUE AUTO_INCREMENT,
  `user_id` INTEGER NOT NULL,
  `token_hash` VARCHAR(64) NOT NULL,
  `issued_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  `expires_at` DATETIME NOT NULL,
  `revoked_at` DATETIME NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `unique_token_hash` (`token_hash`)
);

ALTER TABLE `refresh_tokens` ADD FOREIGN KEY (user_id) REFERENCES `user` (`id`);
