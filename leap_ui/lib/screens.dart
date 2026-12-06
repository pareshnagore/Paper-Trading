import 'package:flutter/material.dart';
import 'api.dart';
import 'order_sheet.dart' show kPortfolios;

String _money(String? v) {
  if (v == null) return '—';
  final d = double.tryParse(v);
  return d == null ? v : d.toStringAsFixed(2);
}

class ErrorBanner extends StatelessWidget {
  const ErrorBanner(this.message, {super.key});
  final String message;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.all(12),
        child: Text(message, style: TextStyle(color: Theme.of(context).colorScheme.error)),
      );
}

// ---------- Dashboard: portfolios, readout, positions, stop change ----------

class DashboardPage extends StatefulWidget {
  const DashboardPage({super.key, required this.api});
  final Api api;

  @override
  State<DashboardPage> createState() => _DashboardPageState();
}

class _DashboardPageState extends State<DashboardPage> {
  List<Map<String, dynamic>> _portfolios = [];
  String? _selected; // portfolio id
  Map<String, dynamic>? _readout;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      _portfolios = await widget.api.portfolios();
      _selected ??= _portfolios.isEmpty ? null : _portfolios.first['id'] as String;
      if (_selected != null) {
        _readout = await widget.api.readout(_selected!);
      }
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _select(String id) async {
    _selected = id;
    await _load();
  }

  Future<void> _editStop(Map<String, dynamic> pos) async {
    final ctrl = TextEditingController(text: pos['stop'] as String? ?? '');
    final result = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Stop for ${pos['instrument_key']}'),
        content: TextField(
          controller: ctrl,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          decoration: const InputDecoration(labelText: 'New stop price'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Save')),
        ],
      ),
    );
    ctrl.dispose();
    if (result == null || result.isEmpty) return;
    try {
      await widget.api.setStop(
        tradeId: pos['trade_id'] as String,
        kind: 'INTRADAY_HARD',
        stopPrice: result,
      );
      await _load();
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = 'Stop not changed: ${e.message}');
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _readout == null) {
      return const Center(child: CircularProgressIndicator());
    }
    final r = _readout;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null) ErrorBanner(_error!),
          Wrap(
            spacing: 8,
            children: [
              for (final p in _portfolios)
                ChoiceChip(
                  label: Text(p['name'] as String),
                  selected: p['id'] == _selected,
                  onSelected: (_) => _select(p['id'] as String),
                ),
            ],
          ),
          const SizedBox(height: 16),
          if (r != null) ...[
            _kv('Equity', _money(r['equity'] as String?)),
            _kv('Cash', _money(r['cash'] as String?)),
            _kv('Free cash', _money(r['free_cash'] as String?)),
            _kv('Reserved cash', _money(r['reserved_cash'] as String?)),
            _kv('Open risk', '${_money(r['open_risk'] as String?)}'
                ' (${r['open_risk_pct'] ?? '—'})'),
            if (r['open_risk_warning'] == true)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 8),
                child: Text('Open risk above 5% of equity. Warning only; orders are not blocked.',
                    style: TextStyle(color: Colors.orange)),
              ),
            if ((r['unvalued_trades'] as List).isNotEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 8),
                child: Text('Some positions have no fresh mark and are not valued.',
                    style: TextStyle(color: Colors.orange)),
              ),
            const Divider(height: 32),
            Text('Positions', style: Theme.of(context).textTheme.titleMedium),
            if ((r['positions'] as List).isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 8),
                child: Text('No open positions.'),
              ),
            for (final raw in r['positions'] as List)
              _PositionTile(
                pos: Map<String, dynamic>.from(raw as Map),
                onEditStop: _editStop,
              ),
            const SizedBox(height: 8),
            Text(r['basis'] as String? ?? '', style: Theme.of(context).textTheme.bodySmall),
          ],
        ],
      ),
    );
  }

  Widget _kv(String k, String v) => ListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        title: Text(k),
        trailing: Text(v, style: const TextStyle(fontFeatures: [FontFeature.tabularFigures()])),
      );
}

class _PositionTile extends StatelessWidget {
  const _PositionTile({required this.pos, required this.onEditStop});
  final Map<String, dynamic> pos;
  final Future<void> Function(Map<String, dynamic>) onEditStop;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: ListTile(
        title: Text('${pos['instrument_key']}  ×${pos['qty']}'),
        subtitle: Text('avg ${_money(pos['avg_cost'] as String?)}  '
            'mark ${_money(pos['mark'] as String?)}  '
            'stop ${_money(pos['stop'] as String?)}  '
            'risk ${_money(pos['planned_risk'] as String?)}'),
        trailing: IconButton(
          icon: const Icon(Icons.edit),
          tooltip: 'Change stop',
          onPressed: () => onEditStop(pos),
        ),
      ),
    );
  }
}

// ---------- Trade entry: order + optional bracket stop ----------

class TradePage extends StatefulWidget {
  const TradePage({super.key, required this.api});
  final Api api;

  @override
  State<TradePage> createState() => _TradePageState();
}

class _TradePageState extends State<TradePage> {
  final _key = TextEditingController(text: 'NSE_EQ|INE002A01018');
  final _symbol = TextEditingController(text: 'RELIANCE');
  final _thesis = TextEditingController();
  final _qty = TextEditingController();
  final _limit = TextEditingController();
  final _stop = TextEditingController();
  String _portfolio = 'Momentum';
  String _side = 'BUY';
  String _type = 'LIMIT';
  String _validity = 'GTC';
  String? _message;
  bool _ok = false;
  bool _busy = false;

  @override
  void dispose() {
    for (final c in [_key, _symbol, _thesis, _qty, _limit, _stop]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    final qty = int.tryParse(_qty.text.trim());
    if (qty == null || qty <= 0) {
      setState(() => _message = 'Quantity must be a positive whole number.');
      return;
    }
    setState(() {
      _busy = true;
      _message = null;
    });
    try {
      final tradeId = await widget.api.createTrade(
        portfolio: _portfolio,
        instrumentKey: _key.text.trim(),
        symbol: _symbol.text.trim(),
        thesis: _thesis.text.trim(),
      );
      final res = await widget.api.placeOrder(
        tradeId: tradeId,
        side: _side,
        orderType: _type,
        qty: qty,
        limitPrice: _type == 'LIMIT' ? _limit.text.trim() : null,
        validity: _validity,
        stopPrice: _side == 'BUY' && _stop.text.trim().isNotEmpty ? _stop.text.trim() : null,
      );
      setState(() {
        _ok = true;
        _message = 'Order ${res['order_id']} placed'
            '${res['stop_rule_id'] != null ? ' with stop ${res['stop_rule_id']}' : ''}.';
      });
    } on ApiException catch (e) {
      setState(() {
        _ok = false;
        _message = e.message;
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        DropdownButtonFormField<String>(
          initialValue: _portfolio,
          decoration: const InputDecoration(labelText: 'Portfolio'),
          items: kPortfolios
              .map((p) => DropdownMenuItem(value: p, child: Text(p)))
              .toList(),
          onChanged: (v) => setState(() => _portfolio = v!),
        ),
        TextField(controller: _symbol, decoration: const InputDecoration(labelText: 'Symbol')),
        TextField(controller: _key, decoration: const InputDecoration(labelText: 'Instrument key')),
        TextField(controller: _thesis, decoration: const InputDecoration(labelText: 'Thesis (optional)')),
        Row(children: [
          Expanded(
            child: DropdownButtonFormField<String>(
              initialValue: _side,
              decoration: const InputDecoration(labelText: 'Side'),
              items: const ['BUY', 'SELL'].map((s) => DropdownMenuItem(value: s, child: Text(s))).toList(),
              onChanged: (v) => setState(() => _side = v!),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: DropdownButtonFormField<String>(
              initialValue: _type,
              decoration: const InputDecoration(labelText: 'Type'),
              items: const ['LIMIT', 'MARKET'].map((s) => DropdownMenuItem(value: s, child: Text(s))).toList(),
              onChanged: (v) => setState(() => _type = v!),
            ),
          ),
        ]),
        TextField(controller: _qty, keyboardType: TextInputType.number,
            decoration: const InputDecoration(labelText: 'Quantity')),
        if (_type == 'LIMIT')
          TextField(controller: _limit,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(labelText: 'Limit price')),
        DropdownButtonFormField<String>(
          initialValue: _validity,
          decoration: const InputDecoration(labelText: 'Validity'),
          items: const ['GTC', 'DAY'].map((s) => DropdownMenuItem(value: s, child: Text(s))).toList(),
          onChanged: (v) => setState(() => _validity = v!),
        ),
        if (_side == 'BUY')
          TextField(controller: _stop,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(
                  labelText: 'Stop price (optional, must be below entry)')),
        const SizedBox(height: 16),
        FilledButton(
          onPressed: _busy ? null : _submit,
          child: Text(_busy ? 'Placing...' : 'Place paper order'),
        ),
        if (_message != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(_message!,
                style: TextStyle(color: _ok ? Colors.green : Theme.of(context).colorScheme.error)),
          ),
        const SizedBox(height: 8),
        const Text('Paper trading only. Nothing is sent to a broker.',
            style: TextStyle(fontSize: 12)),
      ],
    );
  }
}

// ---------- Alerts ----------

class AlertsPage extends StatefulWidget {
  const AlertsPage({super.key, required this.api});
  final Api api;

  @override
  State<AlertsPage> createState() => _AlertsPageState();
}

class _AlertsPageState extends State<AlertsPage> {
  Map<String, dynamic>? _alerts;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      _alerts = await widget.api.alerts();
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    }
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final a = _alerts;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null) ErrorBanner(_error!),
          if (a == null && _error == null)
            const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
          if (a != null) ...[
            _section('Open position with no stop', a['unprotected_positions'] as List,
                (r) => 'trade ${r['trade_id']}  holding ${r['open_qty']} shares  — no stop set'),
            _section('Exit order expired at 15:30, position unprotected', a['expired_exits'] as List,
                (r) => 'trade ${r['trade_id']}  ${r['unfilled_qty']} of ${r['qty']} unfilled'
                    '  (${r['origin']})  holding ${r['open_qty']}'),
            _section('Stop triggered, no bid book (no exit placed)', a['no_book_exits'] as List,
                (r) => 'trade ${r['trade_id']}  ${r['sl_kind']}  filled ${r['filled_qty']}/${r['qty']}'),
            _section('Daily stop waiting for official close', a['pending_eod_confirmation'] as List,
                (r) => 'trade ${r['trade_id']}  ${r['eod_pending_date'] ?? ''}'),
            _section('Exit partly filled (remainder cancelled)', a['unfilled_remainders'] as List,
                (r) => '${r['side']} ${r['qty']} filled ${r['filled_qty']}  ${r['reason'] ?? ''}'),
            _section('Order not being processed', a['matcher_failures'] as List,
                (r) => 'order ${r['order_id']}  ${r['instrument_key'] ?? ''}  ${r['error'] ?? ''}'
                    '  (${r['count']}x)'),
            if (_empty(a))
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 16),
                child: Text('Nothing needs attention.'),
              ),
          ],
        ],
      ),
    );
  }

  static bool _empty(Map<String, dynamic> a) => [
        'unprotected_positions',
        'expired_exits',
        'no_book_exits',
        'pending_eod_confirmation',
        'unfilled_remainders',
        'matcher_failures',
      ].every((k) => (a[k] as List? ?? const []).isEmpty);

  Widget _section(String title, List items, String Function(Map<String, dynamic>) line) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 12, bottom: 4),
          child: Text(title, style: Theme.of(context).textTheme.titleSmall),
        ),
        for (final raw in items)
          Card(child: ListTile(title: Text(line(Map<String, dynamic>.from(raw as Map))))),
      ],
    );
  }
}
