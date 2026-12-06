import 'package:flutter/material.dart';
import 'api.dart';
import 'order_sheet.dart' show kPortfolios;
/// Shared "load then show" helper. Each page calls _load(); the build method renders
/// the loading, error and empty states consistently.
Widget loadingOr({
  required bool loading,
  required String? error,
  required bool empty,
  required String emptyText,
  required List<Widget> children,
}) {
  final body = <Widget>[];
  if (error != null) body.add(_banner(error));
  if (loading && children.isEmpty) {
    body.add(const Padding(
        padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())));
  } else if (empty) {
    body.add(Padding(padding: const EdgeInsets.symmetric(vertical: 16), child: Text(emptyText)));
  }
  body.addAll(children);
  return ListView(padding: const EdgeInsets.all(16), children: body);
}
Widget _banner(String m) => Builder(
      builder: (ctx) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: Text(m, style: TextStyle(color: Theme.of(ctx).colorScheme.error)),
      ),
    );
// ---------- Session: token rotation and feed status ----------
/// Daily token entry. Paste today's Upstox token; the backend restarts the feed with it.
/// The token is never displayed back and never stored by the app.
class SessionPage extends StatefulWidget {
  const SessionPage({super.key, required this.api});
  final Api api;
  @override
  State<SessionPage> createState() => _SessionPageState();
}
class _SessionPageState extends State<SessionPage> {
  final _ctrl = TextEditingController();
  Map<String, dynamic>? _status;
  String? _error;
  String? _message;
  bool _busy = false;
  @override
  void initState() {
    super.initState();
    _refresh();
  }
  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }
  Future<void> _refresh() async {
    try {
      _status = await widget.api.feedStatus();
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    }
    if (mounted) setState(() {});
  }
  Map<String, dynamic>? _check;
  bool _checking = false;

  String _checkText() {
    final c = _check;
    if (_checking) return 'Checking...';
    if (c == null) return 'Not checked yet';
    if (c['upstox_ok'] == true) return 'Accepted by Upstox (${c['user_type'] ?? 'user'})';
    return 'Not accepted: ${c['reason'] ?? 'unknown'}';
  }

  Future<void> _runCheck() async {
    setState(() => _checking = true);
    try {
      _check = await widget.api.sessionCheck();
    } on ApiException catch (e) {
      _check = {'upstox_ok': false, 'reason': e.message};
    } finally {
      if (mounted) setState(() => _checking = false);
    }
  }

  Future<void> _submit() async {
    final token = _ctrl.text.trim();
    if (token.length < 20) {
      setState(() => _error = 'Token looks too short.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _message = null;
    });
    try {
      await widget.api.setToken(token);
      _ctrl.clear();
      _message = 'Feed restarted with the new token.';
      await _refresh();
      await _runCheck();
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }
  @override
  Widget build(BuildContext context) {
    final s = _status;
    final stale = s?['feed_stale'] == true;
    final running = s?['runner_running'] == true;
    final label = !running
        ? 'Feed not running'
        : stale
            ? 'Feed running, no recent frames'
            : 'Feed live';
    final color = !running || stale ? Colors.orange : Colors.green;
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Card(
            child: ListTile(
              leading: Icon(Icons.circle, color: color, size: 14),
              title: Text(label),
              subtitle: Text(s == null
                  ? 'Checking...'
                  : s['feed_age_ms'] == null
                      ? 'No frame received yet'
                      : 'Last frame ${(s['feed_age_ms'] as int) ~/ 1000} s ago'),
              trailing: IconButton(icon: const Icon(Icons.refresh), onPressed: _refresh),
            ),
          ),
          const SizedBox(height: 16),
          Card(
            child: ListTile(
              leading: Icon(
                  _check == null
                      ? Icons.help_outline
                      : (_check!['upstox_ok'] == true ? Icons.verified : Icons.error_outline),
                  color: _check == null
                      ? null
                      : (_check!['upstox_ok'] == true ? Colors.green : Colors.red)),
              title: const Text('Check token with Upstox'),
              subtitle: Text(_checkText()),
              trailing: IconButton(
                  icon: const Icon(Icons.play_arrow),
                  tooltip: 'Check',
                  onPressed: _checking ? null : _runCheck),
            ),
          ),
          const SizedBox(height: 16),
          Text("Today's Upstox token", style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          const Text('Paste the access token from Upstox each morning. It is held in the '
              'backend memory only, is never written to disk, and restarts the feed.'),
          const SizedBox(height: 12),
          TextField(
            controller: _ctrl,
            obscureText: true,
            enabled: !_busy,
            autocorrect: false,
            enableSuggestions: false,
            decoration: const InputDecoration(labelText: 'Access token', border: OutlineInputBorder()),
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: _busy ? null : _submit,
            child: Text(_busy ? 'Restarting feed...' : 'Save token and restart feed'),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
            ),
          if (_message != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Text(_message!, style: const TextStyle(color: Colors.green)),
            ),
        ],
      ),
    );
  }
}
// ---------- Positions: open trades with qty, cost, mark, stop ----------
// ---------- Journal: one trade's thesis, fills and stop history ----------
class JournalPage extends StatefulWidget {
  const JournalPage({super.key, required this.api});
  final Api api;
  @override
  State<JournalPage> createState() => _JournalPageState();
}
class _JournalPageState extends State<JournalPage> {
  String _portfolio = 'Momentum';
  List<Map<String, dynamic>> _trades = [];
  String? _error;
  bool _loading = true;
  @override
  void initState() {
    super.initState();
    _load();
  }
  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final pfs = await widget.api.portfolios();
      final id = pfs.firstWhere((p) => p['name'] == _portfolio)['id'] as String;
      _trades = await widget.api.trades(id);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }
  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _load,
      child: loadingOr(
        loading: _loading,
        error: _error,
        empty: !_loading && _trades.isEmpty && _error == null,
        emptyText: 'No trades in $_portfolio.',
        children: [
          DropdownButtonFormField<String>(
            initialValue: _portfolio,
            decoration: const InputDecoration(labelText: 'Portfolio'),
            items: kPortfolios
                .map((p) => DropdownMenuItem(value: p, child: Text(p)))
                .toList(),
            onChanged: (v) {
              _portfolio = v!;
              _load();
            },
          ),
          for (final t in _trades)
            Card(
              child: ListTile(
                title: Text('${t['instrument_key']}'),
                subtitle: Text('open ${t['open_qty']}  avg ${t['avg_cost'] ?? '—'}\n'
                    '${t['thesis'] ?? 'no thesis recorded'}'),
                isThreeLine: true,
                onTap: () => Navigator.of(context).push(MaterialPageRoute(
                    builder: (_) => TradeDetailPage(api: widget.api, trade: t))),
              ),
            ),
        ],
      ),
    );
  }
}
class TradeDetailPage extends StatefulWidget {
  const TradeDetailPage({super.key, required this.api, required this.trade});
  final Api api;
  final Map<String, dynamic> trade;
  @override
  State<TradeDetailPage> createState() => _TradeDetailPageState();
}
class _TradeDetailPageState extends State<TradeDetailPage> {
  List<Map<String, dynamic>> _orders = [];
  String? _error;
  bool _loading = true;
  @override
  void initState() {
    super.initState();
    _load();
  }
  Future<void> _load() async {
    try {
      _orders = await widget.api.orders(tradeId: widget.trade['trade_id'] as String);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('${widget.trade['instrument_key']}')),
      body: loadingOr(
        loading: _loading,
        error: _error,
        empty: !_loading && _orders.isEmpty && _error == null,
        emptyText: 'No orders on this trade.',
        children: [
          Text('Thesis: ${widget.trade['thesis'] ?? 'none recorded'}'),
          const SizedBox(height: 12),
          Text('Orders', style: Theme.of(context).textTheme.titleSmall),
          for (final o in _orders)
            ListTile(
              dense: true,
              title: Text('${o['side']} ${o['order_type']} ${o['qty']}'
                  '${o['limit_price'] != null ? ' @ ${o['limit_price']}' : ''}'),
              subtitle: Text('${o['status']}  filled ${o['filled_qty']}'
                  '${o['reason'] != null ? '  (${o['reason']})' : ''}'),
            ),
        ],
      ),
    );
  }
}
// ---------- Analytics: per-portfolio summary (limited data so far) ----------
class AnalyticsPage extends StatefulWidget {
  const AnalyticsPage({super.key, required this.api});
  final Api api;
  @override
  State<AnalyticsPage> createState() => _AnalyticsPageState();
}
class _AnalyticsPageState extends State<AnalyticsPage> {
  List<Map<String, dynamic>> _rows = [];
  String? _error;
  bool _loading = true;
  @override
  void initState() {
    super.initState();
    _load();
  }
  Future<void> _load() async {
    try {
      final pfs = await widget.api.portfolios();
      final rows = <Map<String, dynamic>>[];
      for (final p in pfs) {
        final r = await widget.api.readout(p['id'] as String);
        rows.add({'name': p['name'], ...r});
      }
      _rows = rows;
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }
  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _load,
      child: loadingOr(
        loading: _loading,
        error: _error,
        empty: !_loading && _rows.isEmpty && _error == null,
        emptyText: 'No portfolios.',
        children: [
          const Padding(
            padding: EdgeInsets.only(bottom: 8),
            child: Text('Gross figures, charges excluded (v1). Realised P&L and '
                'performance history are not built yet.'),
          ),
          for (final r in _rows)
            Card(
              child: ListTile(
                title: Text('${r['name']}'),
                subtitle: Text('equity ${r['equity']}  cash ${r['cash']}\n'
                    'realised ${r['realised_gross'] ?? '—'}  (gross)\n'
                    'open risk ${r['open_risk']} (${r['open_risk_pct'] ?? '—'})'),
                isThreeLine: true,
              ),
            ),
        ],
      ),
    );
  }
}