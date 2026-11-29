import 'package:flutter/material.dart';

import 'api.dart';

const kPortfolios = ['Momentum', 'Value', 'Swing'];

/// One order-entry screen for both placing and editing.
///
/// Place: opens from a watchlist row or Buy/Sell. Edit: opens prefilled from an unfilled
/// PENDING order. Editing keeps the same screen; the portfolio tab is disabled because a
/// trade cannot move between portfolios without a ledger move (not supported in v1).
class OrderSheet extends StatefulWidget {
  const OrderSheet({
    super.key,
    required this.api,
    required this.symbol,
    this.instrumentKey,
    this.initialSide = 'BUY',
    this.portfolio = 'Momentum',
    this.editOrder,
  });

  final Api api;
  final String symbol;
  final String? instrumentKey;
  final String initialSide;
  final String portfolio;

  /// Set when editing an existing unfilled order. Null means a new order.
  final Map<String, dynamic>? editOrder;

  @override
  State<OrderSheet> createState() => _OrderSheetState();
}

class _OrderSheetState extends State<OrderSheet> {
  late final bool _isEdit = widget.editOrder != null;
  late String _side = (widget.editOrder?['side'] as String?) ?? widget.initialSide;
  late String _type = _initialType();
  late String _portfolio = (widget.editOrder?['portfolio'] as String?) ?? widget.portfolio;
  late String _validity = (widget.editOrder?['validity'] as String?) ?? 'GTC';
  late final _qty = TextEditingController(text: '${widget.editOrder?['qty'] ?? 1}');
  late final _limit = TextEditingController(
      text: widget.editOrder?['limit_price']?.toString() ?? '');
  late final _trigger = TextEditingController(
      text: widget.editOrder?['trigger_price']?.toString() ?? '');
  final _stop = TextEditingController();
  final _thesis = TextEditingController();
  String? _ltp;
  /// Free cash (cash minus reserved) of the selected portfolio, from the portfolio readout.
  double? _freeCash;
  String? _message;
  bool _ok = false;
  bool _busy = false;

  String _initialType() {
    final o = widget.editOrder;
    if (o == null) return 'LIMIT';
    if (o['trigger_price'] != null) return 'TRIGGER';
    return (o['order_type'] as String?) == 'MARKET' ? 'MARKET' : 'LIMIT';
  }

  @override
  void initState() {
    super.initState();
    if (!_isEdit) _loadLtp();
    _loadFunds();
  }

  /// Free cash for the selected portfolio. Unknown leaves the funds line hidden, not zero.
  Future<void> _loadFunds() async {
    try {
      final pfs = await widget.api.portfolios();
      final match = pfs.where((p) => p['name'] == _portfolio);
      if (match.isEmpty) return;
      final r = await widget.api.readout(match.first['id'] as String);
      _freeCash = double.tryParse('${r['free_cash']}');
      if (mounted) setState(() {});
    } on ApiException {
      // Funds line is informational; placing still checks cash on the backend.
    }
  }

  /// Price used for the estimate: limit when set, else LTP for market orders.
  double? get _estPrice {
    if (_type == 'MARKET') return double.tryParse(_ltp ?? '');
    return double.tryParse(_limit.text.trim());
  }

  Widget _fundsLine(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final qty = int.tryParse(_qty.text.trim());
    final price = _estPrice;
    if (_side != 'BUY' || qty == null || qty <= 0 || price == null) {
      return const SizedBox.shrink();
    }
    final need = qty * price;
    final free = _freeCash;
    final ratio = (free == null || free <= 0) ? null : need / free;
    final short = free != null && need > free;
    final color = short ? scheme.error : scheme.onSurfaceVariant;
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Funds needed ≈ ₹${need.toStringAsFixed(0)}',
            style: TextStyle(fontWeight: FontWeight.w700, color: color)),
        Text(
          free == null
              ? 'Free cash unavailable'
              : 'Available in $_portfolio: ₹${free.toStringAsFixed(0)}'
                  '${ratio == null ? '' : ' · ${(ratio * 100).toStringAsFixed(1)}% used'}',
          style: TextStyle(fontSize: 12, color: color),
        ),
        if (short)
          Text('Not enough free cash for this order.',
              style: TextStyle(fontSize: 12, color: scheme.error)),
      ]),
    );
  }

  @override
  void dispose() {
    for (final c in [_qty, _limit, _trigger, _stop, _thesis]) {
      c.dispose();
    }
    super.dispose();
  }

  /// LTP from the watchlist that holds the symbol, used only as a starting limit.
  Future<void> _loadLtp() async {
    try {
      for (final name in kPortfolios) {
        final res = await widget.api.watchlistQuotes(name);
        for (final q in res['quotes'] as List) {
          final m = Map<String, dynamic>.from(q as Map);
          if (m['symbol'] == widget.symbol && m['ltp'] != null) {
            _ltp = m['ltp'] as String;
            if (_limit.text.isEmpty) _limit.text = _ltp!;
            if (mounted) setState(() {});
            return;
          }
        }
      }
    } on ApiException {
      // Price is a convenience. The user can still type a limit.
    }
  }

  /// BUY trigger: limit must be at or above the trigger (app greys out the button otherwise).
  bool get _triggerValid {
    if (_type != 'TRIGGER' || _side != 'BUY') return true;
    final l = double.tryParse(_limit.text.trim());
    final t = double.tryParse(_trigger.text.trim());
    return l != null && t != null && t > 0 && l >= t;
  }

  bool get _canSubmit => !_busy && _triggerValid;

  Future<void> _submit() async {
    final qty = int.tryParse(_qty.text.trim());
    if (qty == null || qty <= 0) {
      setState(() => _message = 'Quantity must be a positive whole number.');
      return;
    }
    if (_type != 'MARKET' && double.tryParse(_limit.text.trim()) == null) {
      setState(() => _message = 'Enter a valid limit price.');
      return;
    }
    setState(() {
      _busy = true;
      _message = null;
    });
    try {
      if (_isEdit) {
        await _saveEdit(qty);
      } else {
        await _placeNew(qty);
      }
    } on ApiException catch (e) {
      _ok = false;
      _message = e.message;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (_ok && mounted) Navigator.of(context).pop(true);
  }

  Future<void> _placeNew(int qty) async {
    final key = widget.instrumentKey ?? await _keyFor(widget.symbol);
    final tradeId = await widget.api.createTrade(
      portfolio: _portfolio,
      instrumentKey: key,
      symbol: widget.symbol,
      thesis: _thesis.text.trim(),
    );
    if (_type == 'TRIGGER') {
      final res = await widget.api.placeTrigger(
        tradeId: tradeId,
        qty: qty,
        limitPrice: _limit.text.trim(),
        triggerPrice: _trigger.text.trim(),
        validity: _validity,
      );
      _ok = true;
      _message = 'Trigger buy ${res['order_id']} waiting at ${res['trigger_price']}.';
    } else {
      final stop = _side == 'BUY' && _stop.text.trim().isNotEmpty ? _stop.text.trim() : null;
      final res = await widget.api.placeOrder(
        tradeId: tradeId,
        side: _side,
        orderType: _type,
        qty: qty,
        limitPrice: _type == 'LIMIT' ? _limit.text.trim() : null,
        validity: _validity,
        stopPrice: stop,
      );
      _ok = true;
      if (_type == 'MARKET') {
        // Market orders fill now or are cancelled; report what the book gave.
        final filled = res['filled_qty'];
        final avg = res['avg_price'];
        _message = 'Market ${_side.toLowerCase()} ${res['order_id']}: $filled of $qty filled'
            '${avg == null ? '' : ' at $avg'}${res['status'] == 'CANCELLED' ? ' (rest cancelled)' : ''}.';
      } else {
        _message = 'Paper ${_side.toLowerCase()} order ${res['order_id']} placed.';
      }
    }
  }

  /// Edit: the backend re-checks cash, refuses fills, and keeps the order id.
  Future<void> _saveEdit(int qty) async {
    final id = widget.editOrder!['id'] as String;
    final trig = _type == 'TRIGGER' ? _trigger.text.trim() : null;
    await widget.api.editOrder(
      orderId: id,
      qty: qty,
      limitPrice: _limit.text.trim(),
      validity: _validity,
      kind: _side == 'BUY' ? _type : null,
      triggerPrice: trig,
    );
    _ok = true;
    _message = 'Order $id updated.';
  }

  /// The instrument key is needed for trade creation. The watchlist API already resolved it.
  Future<String> _keyFor(String symbol) async {
    final lists = await widget.api.watchlists();
    for (final l in lists) {
      for (final i in l['items'] as List) {
        final m = Map<String, dynamic>.from(i as Map);
        if (m['symbol'] == symbol) return m['instrument_key'] as String;
      }
    }
    throw ApiException(404, '$symbol is not in any watchlist; add it first');
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final isBuy = _side == 'BUY';
    final sideColor = isBuy ? Colors.green.shade700 : Colors.red.shade700;
    final title = _isEdit ? 'Edit order' : widget.symbol;

    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
          children: [
            if (!_isEdit) ...[
              Text('LTP ${_fmt(_ltp)}', style: Theme.of(context).textTheme.headlineSmall),
              const SizedBox(height: 16),
            ],
            _Tabs<String>(
              value: _side,
              options: const [('BUY', 'Buy'), ('SELL', 'Sell')],
              onChanged: (v) => setState(() => _side = v),
              colors: {'BUY': Colors.green.shade700, 'SELL': Colors.red.shade700},
            ),
            const SizedBox(height: 12),
            _Tabs<String>(
              value: _type,
              options: [
                const ('LIMIT', 'Limit'),
                const ('MARKET', 'Market'),
                if (isBuy) const ('TRIGGER', 'Trigger'),
              ],
              onChanged: (v) => setState(() => _type = v),
            ),
            const SizedBox(height: 12),
            _Tabs<String>(
              value: _portfolio,
              options: [for (final p in kPortfolios) (p, p)],
              onChanged: (v) {
                setState(() => _portfolio = v);
                _loadFunds();
              },
              enabled: !_isEdit,
            ),
            const SizedBox(height: 12),
            _Tabs<String>(
              value: _validity,
              options: const [('GTC', 'GTC'), ('DAY', 'Day')],
              onChanged: (v) => setState(() => _validity = v),
            ),
            const SizedBox(height: 16),
            TextField(
              controller: _qty,
              keyboardType: TextInputType.number,
              onChanged: (_) => setState(() {}),
              decoration: const InputDecoration(labelText: 'Quantity'),
            ),
            if (_type == 'TRIGGER')
              TextField(
                controller: _trigger,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                onChanged: (_) => setState(() {}),
                decoration: const InputDecoration(labelText: 'Trigger price (LTP)'),
              ),
            if (_type == 'LIMIT' || _type == 'TRIGGER')
              TextField(
                controller: _limit,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                onChanged: (_) => setState(() {}),
                decoration: const InputDecoration(labelText: 'Limit price'),
              ),
            if (isBuy && !_isEdit)
              TextField(
                controller: _stop,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(
                    labelText: 'Stop price (optional, below entry)'),
              ),
            if (!_isEdit)
              TextField(
                controller: _thesis,
                decoration: const InputDecoration(labelText: 'Thesis (optional)'),
              ),
            _fundsLine(context),
            if (_type == 'TRIGGER' && !_triggerValid)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text('Limit must be at or above the trigger price.',
                    style: TextStyle(color: scheme.error, fontSize: 12)),
              ),
            const SizedBox(height: 20),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: _isEdit ? scheme.primary : sideColor,
                minimumSize: const Size.fromHeight(52),
              ),
              onPressed: _canSubmit ? _submit : null,
              child: Text(_busy
                  ? 'Saving...'
                  : _isEdit
                      ? 'Save changes'
                      : '${isBuy ? 'Buy' : 'Sell'} ${widget.symbol} (${_qty.text.trim().isEmpty ? '0' : _qty.text.trim()})'),
            ),
            if (_message != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(_message!,
                    style: TextStyle(color: _ok ? Colors.green.shade700 : scheme.error)),
              ),
            const SizedBox(height: 12),
            const Text('Paper trading only. Nothing is sent to a broker.',
                style: TextStyle(fontSize: 12)),
          ],
        ),
      ),
    );
  }
}

String _fmt(String? v) {
  final d = v == null ? null : double.tryParse(v);
  return d == null ? '—' : d.toStringAsFixed(2);
}

/// Segmented tab row used for side, order type, portfolio and validity.
class _Tabs<T> extends StatelessWidget {
  const _Tabs({
    required this.value,
    required this.options,
    required this.onChanged,
    this.colors = const {},
    this.enabled = true,
  });

  final T value;
  final List<(T, String)> options;
  final ValueChanged<T> onChanged;
  final Map<T, Color> colors;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    return Opacity(
      opacity: enabled ? 1 : 0.5,
      child: IgnorePointer(
        ignoring: !enabled,
        child: SegmentedButton<T>(
          showSelectedIcon: false,
          segments: [
            for (final (v, label) in options) ButtonSegment(value: v, label: Text(label)),
          ],
          selected: {value},
          onSelectionChanged: (s) => onChanged(s.first),
        ),
      ),
    );
  }
}
