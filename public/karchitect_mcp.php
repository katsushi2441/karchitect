<?php
/**
 * Kurage Architect（karchitect）— MCP サーバー（手元の PC に置くブリッジ・1ファイル・依存ライブラリなし・2026-12-05）。
 *
 * サーバーに置いた karchitect.php の AI の窓口（?api=mcp）を、HTTPS 越しに Claude Code / Claude Desktop / Codex などの AI につなぐ。
 * AI は読むだけ：設計の一覧・設計1件の要件（目的・範囲・機能要件・データ・決めたこと）・まだ決まっていないこと。
 * 要件の書き換え・AI との対話・設計書の出力はしない。呼び出しはサーバーの karchitect_data/mcp_log.jsonl に残る。
 *
 * サーバー側の準備（Python の本体だけで使うとき）: 環境変数 KARCHITECT_MCP_TOKEN（32字以上）と KARCHITECT_MCP_USER（単独利用なら不要）を入れて
 *   本体を起動し直し、KARCHITECT_URL に本体の URL（例 http://127.0.0.1:18347）を渡す。
 * サーバー側の準備（PHP の入口 karchitect.php を通すとき）: karchitect_config.php に次の2行を入れる（無ければ窓口は閉じている）
 *   define('KARCHITECT_MCP_TOKEN', '（php -r "echo bin2hex(random_bytes(32));" で作った文字列）');
 *   define('KARCHITECT_MCP_USER', '（どの利用者の設計を読ませるか。ログインの利用者名）');
 *
 * 手元の PC での登録（Claude Code）:
 *   claude mcp add karchitect \
 *     -e KARCHITECT_URL=https://example.co.jp/karchitect.php \
 *     -e KARCHITECT_TOKEN=（サーバーに入れた合言葉） \
 *     -- php /path/to/karchitect_mcp.php
 *
 * AI の名前を記録に残すとき: KARCHITECT_AGENT=Claude
 * プロトコル: MCP stdio transport（JSON-RPC 2.0・1行1メッセージ）。
 */
if (PHP_SAPI !== 'cli') { http_response_code(404); exit; }

$URL = (getenv('KARCHITECT_URL') ? getenv('KARCHITECT_URL') : '');
$TOKEN = (getenv('KARCHITECT_TOKEN') ? getenv('KARCHITECT_TOKEN') : '');
$AGENT = (getenv('KARCHITECT_AGENT') ? getenv('KARCHITECT_AGENT') : 'AI');

if ($URL === '' || $TOKEN === '') {
    fwrite(STDERR, "KARCHITECT_URL と KARCHITECT_TOKEN を環境変数で渡してください。\n例: claude mcp add karchitect -e KARCHITECT_URL=https://example.co.jp/karchitect.php -e KARCHITECT_TOKEN=xxxx -- php " . __FILE__ . "\n");
    exit(1);
}
if (stripos($URL, 'https://') !== 0 && stripos($URL, 'http://127.0.0.1') !== 0 && stripos($URL, 'http://localhost') !== 0) {
    fwrite(STDERR, "KARCHITECT_URL は https:// で指定してください（合言葉が平文で流れるため）。\n");
    exit(1);
}

function kar_bridge_api($cmd, $args)
{
    // PHP の入口（…/karchitect.php）なら ?api=mcp、Python の本体（http://127.0.0.1:18347 など）なら /mcp
    $u = $GLOBALS['URL'];
    $endpoint = preg_match('#\.php($|\?)#', $u) ? $u . (strpos($u, '?') === false ? '?' : '&') . 'api=mcp' : rtrim($u, '/') . '/mcp';
    $ch = curl_init($endpoint);
    curl_setopt_array($ch, array(
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => json_encode(array('cmd' => $cmd, 'args' => $args ? $args : new stdClass(), 'agent' => $GLOBALS['AGENT']), JSON_UNESCAPED_UNICODE),
        CURLOPT_HTTPHEADER => array('Content-Type: application/json', 'X-KArchitect-MCP-Token: ' . $GLOBALS['TOKEN']),
        CURLOPT_RETURNTRANSFER => true, CURLOPT_TIMEOUT => 40, CURLOPT_CONNECTTIMEOUT => 10, CURLOPT_FOLLOWLOCATION => false,
    ));
    $body = curl_exec($ch); $err = curl_error($ch); $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE); curl_close($ch);
    if ($body === false) { return array(false, 'サーバーにつながりません: ' . $err); }
    $j = json_decode((string)$body, true);
    if (!is_array($j)) { return array(false, 'API の応答が JSON ではありません（HTTP ' . $code . '）。KARCHITECT_URL が karchitect.php を指しているか、設定に KARCHITECT_MCP_TOKEN があるかを確かめてください。'); }
    if ($code !== 200) { return array(false, isset($j['error']) ? (string)$j['error'] : 'エラー（HTTP ' . $code . '）'); }
    return array(true, json_encode($j, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT));
}

function kar_schema_($props, $req = array()) { return array('type' => 'object', 'properties' => $props ? $props : new stdClass(), 'required' => $req); }
$PID = array('type' => 'string', 'description' => '設計の id（arch_projects の id・12桁）');
$TOOLS = array(
    array('name' => 'arch_projects', 'description' => '設計（プロジェクト）の一覧。段階（discover→clarify→specify→plan→design→review→ready）と、要件の埋まり具合（%）。', 'inputSchema' => kar_schema_(array())),
    array('name' => 'arch_project', 'description' => '設計1件の要件のまとめ。目的・使う人・範囲（やる／やらない）・機能要件（優先度・受入条件）・データ・決めたこと・制約・設計上の注意・次にやること。', 'inputSchema' => kar_schema_(array('project_id' => $PID), array('project_id'))),
    array('name' => 'arch_questions', 'description' => '設計1件の、まだ決まっていないこと（未決事項）。先に決めないと進めないもの（blocking）から順に。打ち合わせの前に、確認することを洗い出すのに使う。', 'inputSchema' => kar_schema_(array('project_id' => $PID), array('project_id'))),
);
$MAP = array('arch_projects' => 'projects', 'arch_project' => 'project', 'arch_questions' => 'questions');

function kar_reply($id, $result) { fwrite(STDOUT, json_encode(array('jsonrpc' => '2.0', 'id' => $id, 'result' => $result), JSON_UNESCAPED_UNICODE) . "\n"); fflush(STDOUT); }
function kar_reply_err($id, $code, $msg) { fwrite(STDOUT, json_encode(array('jsonrpc' => '2.0', 'id' => $id, 'error' => array('code' => $code, 'message' => $msg)), JSON_UNESCAPED_UNICODE) . "\n"); fflush(STDOUT); }

while (($line = fgets(STDIN)) !== false) {
    $line = trim($line);
    if ($line === '') { continue; }
    $m = json_decode($line, true);
    if (!is_array($m)) { kar_reply_err(null, -32700, 'Parse error'); continue; }
    $id = isset($m['id']) ? $m['id'] : null;
    $method = isset($m['method']) ? (string)$m['method'] : '';
    if ($id === null) { continue; }
    switch ($method) {
        case 'initialize':
            kar_reply($id, array('protocolVersion' => isset($m['params']['protocolVersion']) ? (string)$m['params']['protocolVersion'] : '2025-06-18', 'capabilities' => array('tools' => new stdClass()),
                'serverInfo' => array('name' => 'karchitect', 'version' => '1.0.0'),
                'instructions' => 'Kurage Architect（AI と対話して要件定義書・設計書をつくる）を読むだけの窓口です。要件定義で決まったこと・まだ決まっていないことを読み、打ち合わせで確認することをまとめる、開発を始める前に機能要件と受入条件を確かめる、といった使い方をします。要件の書き換え・設計書の出力はできません。呼び出しはサーバーに記録されます。'));
            break;
        case 'ping': kar_reply($id, array()); break;
        case 'tools/list': kar_reply($id, array('tools' => $TOOLS)); break;
        case 'tools/call':
            $name = isset($m['params']['name']) ? (string)$m['params']['name'] : '';
            $args = isset($m['params']['arguments']) ? (array)$m['params']['arguments'] : array();
            if (!isset($MAP[$name])) { kar_reply($id, array('content' => array(array('type' => 'text', 'text' => 'この道具は使えません: ' . $name)), 'isError' => true)); break; }
            list($ok, $text) = kar_bridge_api($MAP[$name], $args);
            kar_reply($id, array('content' => array(array('type' => 'text', 'text' => $text)), 'isError' => !$ok));
            break;
        default: kar_reply_err($id, -32601, 'Method not found: ' . $method);
    }
}
