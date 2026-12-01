<?php
// Apply explicitly requested credentials to the built-in super administrator.
try {
    $o = json_decode(file_get_contents('/data/options.json'), true, 512, JSON_THROW_ON_ERROR);
    $password = $o['admin_password'] ?? '';
    $reset = $o['admin_reset_credentials'] ?? false;
    $marker = '/data/xibo/admin-reset-applied';
    if (!$reset && is_file($marker)) unlink($marker);
    if ($password === '' && !$reset) exit(0);
    if ($reset && is_file($marker)) exit(0);
    $name = $o['admin_username'] ?? 'xibo_admin';
    if (!is_string($name) || !preg_match('/^[a-zA-Z0-9_.@-]{1,50}$/D', $name) ||
        !is_string($password) || strlen($password) < 12 || strlen($password) > 72 || str_contains($password, "\0")) {
        throw new RuntimeException('Invalid credentials');
    }
    $db = new PDO('mysql:host='.getenv('MYSQL_HOST').';port='.getenv('MYSQL_PORT').';dbname='.getenv('MYSQL_DATABASE').';charset=utf8mb4', getenv('MYSQL_USER'), getenv('MYSQL_PASSWORD'), [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $db->beginTransaction();
    $u = $db->query('SELECT UserName, UserPassword, CSPRNG, userTypeId FROM `user` WHERE UserID=1 FOR UPDATE')->fetch(PDO::FETCH_ASSOC);
    if (!$u || (int)$u['userTypeId'] !== 1) throw new RuntimeException('Built-in administrator missing');
    $default = $u['UserName'] === 'xibo_admin' && ((int)$u['CSPRNG'] === 0 ? hash_equals(md5('password'), $u['UserPassword']) : password_verify('password', $u['UserPassword']));
    if (!$default && !$reset) { $db->rollBack(); exit(0); }
    $q = $db->prepare('SELECT UserID FROM `user` WHERE UserName=? AND UserID<>1');
    $q->execute([$name]);
    if ($q->fetch()) throw new RuntimeException('Username already exists');
    $q = $db->prepare('UPDATE `user` SET UserName=?, UserPassword=?, CSPRNG=2, isPasswordChangeRequired=0 WHERE UserID=1');
    $q->execute([$name, password_hash($password, PASSWORD_DEFAULT)]);
    $q = $db->prepare('UPDATE `group` SET `group`=? WHERE groupId=3 AND isUserSpecific=1');
    $q->execute([$name]);
    $db->commit();
    if ($reset) { if (file_put_contents($marker, 'applied', LOCK_EX) === false) throw new RuntimeException('Cannot save reset marker'); chmod($marker, 0600); }
    echo "[Xibo CMS] Administrator credentials applied.\n";
} catch (Throwable $e) {
    fwrite(STDERR, "[Xibo CMS] Administrator credential setup failed; check options and database.\n");
    exit(1);
}
