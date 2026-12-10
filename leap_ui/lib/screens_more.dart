import 'package:flutter/material.dart';
import 'api.dart';
import 'format.dart';
import 'order_sheet.dart' show kPortfolios;
import 'theme.dart';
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
// ---------- Trade log: every trade with gross, charges and net ----------

/// One list of trades per portfolio, filtered by state. Closed rows carry the three figures the
/// owner asked for: gross, total charges, net. The charge breakup lives on the Ledger screen.
class TradeLogPage extends StatefulWidget {
  const TradeLogPage({super.key, required this.api});
  final Api api;

  @override
  State<TradeLogPage> createState() => _TradeLogPageState();
}

class _TradeLogPageState extends State<TradeLogPage> {
  String _portfolio = 'Momentum';
  String _filter = 'All';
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

  /// Open means something is live: shares held, a working order, or a stop waiting for its fill.
  /// A trade with no fills whose order was cancelled is an idea, not an open position.
  static bool _isOpen(Map<String, dynamic> t) =>
      (t['open_qty'] as int? ?? 0) > 0 || t['has_live_order'] == true;

  /// The date a row is ordered by: its exit once closed, otherwise its entry. Inside one tab the
  /// two meanings never mix (an open trade has no exit), and in All it puts a trade where it last
  /// happened: the exit if there is one, else the entry.
  static int? _sortMs(Map<String, dynamic> t) =>
      (t['closed_at_ms'] as int?) ?? (t['opened_at_ms'] as int?);

  List<Map<String, dynamic>> get _shown {
    final out = _trades.where((t) {
      if (_filter == 'Open') return _isOpen(t);
      if (_filter == 'Closed') return t['status'] == 'CLOSED';
      return true;
    }).toList();
    // Newest first, undated rows last. The API order is by creation; sorting here keeps one rule
    // for all three tabs instead of asking the API for three orders.
    out.sort((a, b) {
      final ka = _sortMs(a), kb = _sortMs(b);
      if (ka == null) return kb == null ? 0 : 1;
      if (kb == null) return -1;
      return kb.compareTo(ka);
    });
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final shown = _shown;
    // The two controls stay put; only the list below them shows the loading, empty and error
    // states, so "No Open trades." appears where the trades would be, not above the tabs.
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Portfolios as tabs, the same control as the All/Open/Closed row below. Four names
              // need a smaller label and tight padding to fit one row on a phone screen.
              SegmentedButton<String>(
                showSelectedIcon: false,
                style: const ButtonStyle(
                  visualDensity: VisualDensity.compact,
                  textStyle: WidgetStatePropertyAll(TextStyle(fontSize: 12)),
                  padding: WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 6, vertical: 8)),
                ),
                segments: [
                  for (final p in kPortfolios) ButtonSegment(value: p, label: Text(p)),
                ],
                selected: {_portfolio},
                onSelectionChanged: (s) {
                  _portfolio = s.first;
                  _load();
                },
              ),
              const SizedBox(height: 10),
              SegmentedButton<String>(
                segments: const [
                  ButtonSegment(value: 'All', label: Text('All')),
                  ButtonSegment(value: 'Open', label: Text('Open')),
                  ButtonSegment(value: 'Closed', label: Text('Closed')),
                ],
                selected: {_filter},
                onSelectionChanged: (s) => setState(() => _filter = s.first),
              ),
            ],
          ),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _load,
            child: loadingOr(
              loading: _loading,
              error: _error,
              empty: !_loading && shown.isEmpty && _error == null,
              emptyText: _filter == 'All' ? 'No trades in $_portfolio.' : 'No $_filter trades.',
              children: [
                for (final t in shown)
                  Card(
                    child: ListTile(
                      title: Text(_symbol(t)),
                      subtitle: Text(_line(t)),
                      isThreeLine: true,
                      trailing:
                          t['status'] == 'CLOSED' ? Text(signedInr(t['realised_net'])) : null,
                      onTap: () => Navigator.of(context).push(MaterialPageRoute(
                          builder: (_) => TradeDetailPage(api: widget.api, trade: t))),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  static String _symbol(Map<String, dynamic> t) {
    final s = t['symbol'] as String?;
    return s == null || s.isEmpty ? '${t['instrument_key']}' : s;
  }

  static String _line(Map<String, dynamic> t) {
    final opened = t['opened_at_ms'] as int?;
    final closed = t['closed_at_ms'] as int?;
    final entry = opened == null ? 'entry date unknown' : 'entered ${fmtDate(opened)}';
    final exit = closed == null ? '' : '  ·  exited ${fmtDate(closed)}';
    if (t['status'] != 'CLOSED' && !_isOpen(t)) {
      return 'no live order: nothing filled, nothing working\n$entry';
    }
    if (t['status'] != 'CLOSED') {
      return 'open ${t['open_qty']}  avg ${price(t['avg_cost'])}  ·  $entry\n'
          '${t['thesis'] ?? 'no thesis recorded'}';
    }
    return 'gross ${signedInr(t['realised_gross'])}   charges ${inr(t['charges'])}\n'
        '${t['exit_how'] == 'STOP' ? 'stop hit' : 'manual exit'}$exit';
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
  Map<String, dynamic>? _detail;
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
      _detail = await widget.api.trade(widget.trade['trade_id'] as String);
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
    final d = _detail;
    return Scaffold(
      appBar: AppBar(title: Text('${widget.trade['symbol'] ?? widget.trade['instrument_key']}')),
      body: loadingOr(
        loading: _loading,
        error: _error,
        empty: !_loading && _orders.isEmpty && _error == null,
        emptyText: 'No orders on this trade.',
        children: [
          Text('Thesis: ${widget.trade['thesis'] ?? 'none recorded'}'),
          if (d != null) ...[
            const SizedBox(height: 12),
            Row(children: [
              Expanded(child: _Figure(label: 'Gross', value: signedInr(d['realised_gross']))),
              Expanded(child: _Figure(label: 'Charges', value: inr(d['charges']))),
              Expanded(child: _Figure(label: 'Net', value: signedInr(d['realised_net']))),
            ]),
          ],
          const SizedBox(height: 12),
          Text('Orders', style: Theme.of(context).textTheme.titleSmall),
          for (final o in _orders)
            ListTile(
              dense: true,
              title: Text('${o['side']} ${o['order_type']} ${o['qty']}'
                  '${o['limit_price'] != null ? ' @ ${price(o['limit_price'])}' : ''}'),
              subtitle: Text('${o['status']}  filled ${o['filled_qty']}'
                  '${o['reason'] != null ? '  (${o['reason']})' : ''}'),
            ),
        ],
      ),
    );
  }
}

class _Figure extends StatelessWidget {
  const _Figure({required this.label, required this.value});
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(label, style: tt.labelSmall),
      Text(value, style: tt.titleSmall?.copyWith(fontWeight: FontWeight.w700)),
    ]);
  }
}

// ---------- Ledger: every cash movement with its running balance ----------

/// The ledger is where the charge breakup lives: one row per component (brokerage, STT on each leg,
/// exchange, SEBI, stamp duty, DP, GST), each a debit, beside the fills they belong to.
class LedgerPage extends StatefulWidget {
  const LedgerPage({super.key, required this.api});
  final Api api;

  @override
  State<LedgerPage> createState() => _LedgerPageState();
}

class _LedgerPageState extends State<LedgerPage> {
  String _portfolio = 'Momentum';
  Map<String, dynamic>? _data;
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
      _data = await widget.api.ledger(id, limit: 200);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final d = _data;
    final scheme = Theme.of(context).colorScheme;
    final rows = (d?['rows'] as List? ?? const [])
        .map((r) => Map<String, dynamic>.from(r as Map))
        .toList();
    final components = (d?['charges_by_component'] as List? ?? const [])
        .map((r) => Map<String, dynamic>.from(r as Map))
        .toList();
    return RefreshIndicator(
      onRefresh: _load,
      child: loadingOr(
        loading: _loading,
        error: _error,
        empty: !_loading && rows.isEmpty && _error == null,
        emptyText: 'No cash movements in $_portfolio yet.',
        children: [
          DropdownButtonFormField<String>(
            initialValue: _portfolio,
            decoration: const InputDecoration(labelText: 'Portfolio'),
            items: kPortfolios.map((p) => DropdownMenuItem(value: p, child: Text(p))).toList(),
            onChanged: (v) {
              _portfolio = v!;
              _load();
            },
          ),
          if (d != null) ...[
            const SizedBox(height: 10),
            Row(children: [
              Expanded(child: _Figure(label: 'Capital', value: inr(d['initial_capital']))),
              Expanded(child: _Figure(label: 'Cash now', value: inr(d['cash']))),
            ]),
            if (components.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text('Charges so far', style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: 6),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final c in components)
                    TagChip(
                        label: '${_componentLabel('${c['component']}')} ${inr(c['amount'])}',
                        color: scheme.primary),
                ],
              ),
            ],
          ],
          const SizedBox(height: 8),
          for (final r in rows.reversed)
            Card(
              margin: const EdgeInsets.only(bottom: 6),
              child: ListTile(
                dense: true,
                leading: Icon(_kindIcon('${r['kind']}'), size: 18),
                title: Text(_rowTitle(r)),
                subtitle: Text('${_ledgerDate(r['ts_ms'] as int?)}  ·  ${inr(r['balance'])}'),
                trailing: Text(
                  signedInr(r['amount']),
                  style: TextStyle(
                      fontWeight: FontWeight.w600,
                      color: _num(r['amount']) < 0 ? scheme.onSurface : Brand.buy),
                ),
              ),
            ),
        ],
      ),
    );
  }

  static String _rowTitle(Map<String, dynamic> r) {
    final sym = r['symbol'] as String?;
    final detail = r['detail'] as String? ?? '';
    if (r['kind'] == 'CHARGE') return '${_componentLabel('${r['component']}')}  $detail';
    if (r['kind'] == 'CAPITAL') return 'Opening capital';
    return '${r['kind']}  ${sym ?? ''}  $detail';
  }
}

IconData _kindIcon(String kind) {
  switch (kind) {
    case 'CAPITAL':
      return Icons.account_balance;
    case 'BUY':
      return Icons.arrow_upward;
    case 'SELL':
      return Icons.arrow_downward;
    default:
      return Icons.receipt_long;
  }
}

String _componentLabel(String kind) {
  switch (kind) {
    case 'BROKERAGE':
      return 'Brokerage';
    case 'STT_BUY':
      return 'STT (buy)';
    case 'STT_SELL':
      return 'STT (sell)';
    case 'EXCHANGE':
      return 'Exchange';
    case 'SEBI':
      return 'SEBI';
    case 'GST':
      return 'GST';
    case 'STAMP_BUY':
      return 'Stamp duty';
    case 'DP':
      return 'DP charge';
    default:
      return kind;
  }
}

double _num(Object? v) => v == null ? 0 : (double.tryParse('$v') ?? 0);

String _ledgerDate(int? ms) {
  if (ms == null) return '—';
  final d = DateTime.fromMillisecondsSinceEpoch(ms, isUtc: true)
      .add(const Duration(hours: 5, minutes: 30));
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  final hh = d.hour.toString().padLeft(2, '0');
  final mm = d.minute.toString().padLeft(2, '0');
  return '${d.day} ${months[d.month - 1]} $hh:$mm';
}
