import 'package:flutter/material.dart';

import 'api.dart';
import 'format.dart';

const kPortfolios = ['Momentum', 'Value', 'Swing', 'Volume'];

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
  /// A bracket stop on a new buy is a fixed price unless this is on, in which case the same field
  /// holds the trailing gap in rupees: the stop then follows the high, that far behind.
  bool _trailStop = false;
  /// The trade's protection as the backend reports it: an order, a pending stop, or null.
  /// Shown (and changeable) while editing an unfilled buy, so protection set before the fill is
  /// visible instead of hidden in the database.
  Map<String, dynamic>? _tradeStop;

  Map<String, dynamic>? _initialStop() {
    final s = widget.editOrder?['stop'];
    return s is Map ? Map<String, dynamic>.from(s) : null;
  }
  String? _ltp;
  /// Free cash (cash minus reserved) of the selected portfolio, from the portfolio readout.
  double? _freeCash;
  /// Equity of the selected portfolio: the base every risk figure is a percentage of.
  double? _equity;
  /// Aggregate open risk already committed by this portfolio's stops, in rupees.
  double? _openRisk;
  /// The sizing rule the backend applies (1% of equity per trade unless it changes there).
  double? _riskPctPerTrade;
  /// Slot usage of the selected portfolio, when it has a cap (Volume). Null limit = no cap.
  int? _slotsUsed;
  int? _slotsLimit;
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
    _tradeStop = _initialStop();
    if (!_isEdit) _loadLtp();
    _loadFunds();
  }

  /// Free cash, equity and open risk for the selected portfolio. Unknown leaves the lines hidden
  /// rather than showing a wrong number; placing still checks cash on the backend.
  Future<void> _loadFunds() async {
    for (var attempt = 0; attempt < 2; attempt++) {
      try {
        final pfs = await widget.api.portfolios();
        final match = pfs.where((p) => p['name'] == _portfolio);
        if (match.isEmpty) return;
        final r = await widget.api.readout(match.first['id'] as String);
        _freeCash = double.tryParse('${r['free_cash']}');
        _equity = double.tryParse('${r['equity']}');
        _openRisk = double.tryParse('${r['open_risk']}');
        _riskPctPerTrade = double.tryParse('${r['risk_pct_per_trade']}');
        _slotsUsed = r['slots_used'] as int?;
        _slotsLimit = r['slots_limit'] as int?;
        if (mounted) setState(() {});
        return;
      } on ApiException {
        // A cold start on mobile data drops the first request often enough to retry once.
        if (attempt == 1 || !mounted) return;
        await Future<void>.delayed(const Duration(milliseconds: 700));
      }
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
    // The order's share is measured against the portfolio's total funds (equity: cash plus the
    // marked value of open positions) — the same base the 1%/5% risk rules use. Measured against
    // free cash it read far too high: one order looked like 40% "used" of a half-empty purse.
    final equity = _equity;
    final ratio = (equity == null || equity <= 0) ? null : need / equity;
    final short = free != null && need > free;
    final color = short ? scheme.error : scheme.onSurfaceVariant;
    final parts = <String>[
      free == null ? 'Free cash unavailable' : 'Free in $_portfolio: ${inr(free)}',
      if (ratio != null) '${(ratio * 100).toStringAsFixed(1)}% of ${inr(equity)} total',
    ];
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Funds needed ≈ ${inr(need)}',
            style: TextStyle(fontWeight: FontWeight.w700, color: color)),
        Text(parts.join(' · '), style: TextStyle(fontSize: 12, color: color)),
        if (short)
          Text('Not enough free cash for this order.',
              style: TextStyle(fontSize: 12, color: scheme.error)),
      ]),
    );
  }

  /// What the stop costs if it is hit: the number that should decide the quantity.
  ///
  /// A fixed stop risks (entry - stop) per share; a trailing stop risks the gap, because the stop
  /// starts that far behind the entry by construction. Shown only when the figure is below the
  /// intended entry, so it never guesses. Charges are left out on purpose: this is price risk.
  /// A stop is not a fill guarantee, hence "to stop".
  Widget _riskLine(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final qty = int.tryParse(_qty.text.trim());
    final entry = _estPrice;
    final typed = double.tryParse(_stop.text.trim());
    final equity = _equity;
    if (_side != 'BUY' || _isEdit || qty == null || qty <= 0 || entry == null ||
        typed == null || typed <= 0 || equity == null || equity <= 0) {
      return const SizedBox.shrink();
    }
    final perShare = _trailStop ? typed : entry - typed;
    if (perShare <= 0) return const SizedBox.shrink();
    final risk = qty * perShare;
    final pct = risk / equity;
    final rule = _riskPctPerTrade ?? 0.01;
    final capQty = (equity * rule / perShare).floor();
    final after = ((_openRisk ?? 0) + risk) / equity;
    final overCap = qty > capQty;
    final overWarn = after > 0.05;
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(
          'Risk to stop ${inr(risk)} · ${(pct * 100).toStringAsFixed(2)}% of $_portfolio equity',
          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: scheme.onSurfaceVariant),
        ),
        if (overCap)
          Text('1% cap ≈ $capQty shares',
              style: TextStyle(fontSize: 12, color: scheme.tertiary)),
        if (overWarn)
          Text(
            'Portfolio risk after this ${(after * 100).toStringAsFixed(1)}%',
            style: TextStyle(fontSize: 12, color: scheme.error),
          ),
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

  bool get _canSubmit => !_busy && _triggerValid && !_slotsFull;

  /// A new buy that would open a position beyond the portfolio's cap. The backend refuses the same
  /// combination, so the button being disabled never hides a rule the API would allow.
  bool get _slotsFull =>
      _side == 'BUY' && !_isEdit && _slotsLimit != null && (_slotsUsed ?? 0) >= _slotsLimit!;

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
      final stop = _side == 'BUY' ? _stop.text.trim() : '';
      final hasStop = stop.isNotEmpty;
      final res = await widget.api.placeOrder(
        tradeId: tradeId,
        side: _side,
        orderType: _type,
        qty: qty,
        limitPrice: _type == 'LIMIT' ? _limit.text.trim() : null,
        validity: _validity,
        stopKind: _trailStop ? 'TRAILING_GAP' : 'INTRADAY_HARD',
        stopPrice: hasStop && !_trailStop ? stop : null,
        trailGap: hasStop && _trailStop ? stop : null,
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

  static const _stopKinds = [
    ('INTRADAY_HARD', 'Instant (LTP)'),
    ('CANDLE15_CLOSE', '15-min candle close'),
    ('DAILY_CLOSE', 'EOD close'),
    ('TRAILING_GAP', 'Trailing gap'),
  ];

  String _stopKindLabel(String? kind) {
    for (final k in _stopKinds) {
      if (k.$1 == kind) return k.$2;
    }
    return kind ?? '—';
  }

  /// Price this order would fill at, for validating a stop set before the entry fills.
  String? get _plannedEntryForStop {
    final t = _type == 'TRIGGER' ? _trigger.text.trim() : _limit.text.trim();
    return t.isEmpty ? null : t;
  }

  /// Set or change the trade's protection from the order sheet. Before the fill the backend keeps
  /// it as a pending stop; after it, this replaces the stop-loss sell.
  Future<void> _editStop() async {
    final cur = _tradeStop;
    final picked = await showDialog<(String, String)>(
      context: context,
      builder: (ctx) {
        var kind = (cur?['sl_kind'] as String?) ?? 'INTRADAY_HARD';
        // A trailing stop is quoted by its gap, every other rule by its trigger price.
        var price = kind == 'TRAILING_GAP'
            ? (cur?['trail_gap']?.toString() ?? '')
            : (cur?['trigger_price']?.toString() ?? '');
        String? error;
        return StatefulBuilder(builder: (ctx, setLocal) {
          return AlertDialog(
            title: const Text('Stop-loss'),
            content: Column(mainAxisSize: MainAxisSize.min, children: [
              DropdownButtonFormField<String>(
                initialValue: kind,
                decoration: const InputDecoration(labelText: 'Rule'),
                items: [
                  for (final k in _stopKinds)
                    DropdownMenuItem(value: k.$1, child: Text(k.$2)),
                ],
                onChanged: (v) => setLocal(() {
                  kind = v ?? kind;
                  price = '';
                }),
              ),
              TextFormField(
                key: ValueKey(kind),
                initialValue: price,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: InputDecoration(
                    labelText: kind == 'TRAILING_GAP' ? 'Gap (₹)' : 'Stop price'),
                onChanged: (v) => setLocal(() => price = v),
              ),
              if (error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(error!,
                      style: TextStyle(fontSize: 12, color: Theme.of(ctx).colorScheme.error)),
                ),
            ]),
            actions: [
              TextButton(onPressed: () => Navigator.of(ctx).pop(null), child: const Text('Cancel')),
              FilledButton(
                onPressed: () {
                  final p = price.trim();
                  if (p.isEmpty || (double.tryParse(p) ?? 0) <= 0) {
                    setLocal(() => error = kind == 'TRAILING_GAP'
                        ? 'Enter a gap above zero.'
                        : 'Enter a stop price above zero.');
                    return;
                  }
                  Navigator.of(ctx).pop((kind, p));
                },
                child: const Text('Save'),
              ),
            ],
          );
        });
      },
    );
    if (picked == null || !mounted) return;
    final (kind, price) = picked;
    final trailing = kind == 'TRAILING_GAP';
    try {
      final res = await widget.api.setStop(
        tradeId: widget.editOrder!['trade_id'] as String,
        kind: kind,
        stopPrice: trailing ? null : price,
        trailGap: trailing ? price : null,
        plannedEntry: _plannedEntryForStop,
      );
      setState(() {
        _tradeStop = res;
        _ok = true;
        _message = trailing ? 'Trailing stop: gap ₹$price.' : 'Stop set at $price.';
      });
    } on ApiException catch (e) {
      setState(() {
        _ok = false;
        _message = e.message;
      });
    }
  }

  Widget _slotsLine(BuildContext context) {
    if (_slotsLimit == null) return const SizedBox.shrink();
    final scheme = Theme.of(context).colorScheme;
    final full = _slotsFull;
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Text(
        full
            ? '$_portfolio is full: ${_slotsUsed ?? 0} of $_slotsLimit positions. '
                'Exit one to open another.'
            : 'Slots in $_portfolio: ${_slotsUsed ?? 0} of $_slotsLimit',
        style: TextStyle(fontSize: 12, color: full ? scheme.error : scheme.onSurfaceVariant),
      ),
    );
  }

  Widget _protectionCard(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final s = _tradeStop;
    final price = s?['trigger_price']?.toString();
    final gap = s?['trail_gap']?.toString();
    final title = s == null
        ? 'No stop set'
        : gap != null
            ? 'Trailing, gap ₹$gap${price == null ? '' : ' · stop ₹$price'}'
            : '${_stopKindLabel(s['sl_kind'] as String?)} · ₹${price ?? '—'}';
    final detail = s == null
        ? 'Held as a pending stop until the buy fills, then a stop-loss sell.'
        : s['state'] == 'PENDING_ENTRY'
            ? (gap != null
                ? 'Arms when the buy fills, anchored to the fill price.'
                : 'Arms when the buy fills.')
            : s['fired'] == true
                ? 'Fired and selling.'
                : gap != null
                    ? 'Follows the high, the gap behind. Never moves down.'
                    : 'Waiting for the price to reach it.';
    return Card(
      margin: const EdgeInsets.only(top: 16),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Expanded(
                child: Text('Protection', style: TextStyle(fontWeight: FontWeight.w700))),
            TextButton.icon(
              onPressed: _busy ? null : _editStop,
              icon: Icon(s == null ? Icons.add : Icons.edit, size: 16),
              label: Text(s == null ? 'Set stop' : 'Change'),
            ),
          ]),
          Text(
            title,
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 2),
          Text(detail, style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
        ]),
      ),
    );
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
              Text('LTP ${price(_ltp)}', style: Theme.of(context).textTheme.headlineSmall),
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
            if (isBuy && !_isEdit) ...[
              TextField(
                controller: _stop,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                onChanged: (_) => setState(() {}),
                decoration: InputDecoration(
                    labelText: _trailStop
                        ? 'Trail gap (optional, ₹ behind the high)'
                        : 'Stop price (optional, below entry)'),
              ),
              if (_stop.text.trim().isNotEmpty)
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    onPressed: () => setState(() => _trailStop = !_trailStop),
                    icon: Icon(_trailStop ? Icons.trending_up : Icons.trending_flat, size: 16),
                    label: Text(_trailStop
                        ? 'Trailing stop: follows the high. Tap for a fixed stop.'
                        : 'Fixed stop. Tap for a trailing stop.'),
                  ),
                ),
            ],
            if (!_isEdit)
              TextField(
                controller: _thesis,
                decoration: const InputDecoration(labelText: 'Thesis (optional)'),
              ),
            _fundsLine(context),
            _riskLine(context),
            _slotsLine(context),
            if (_isEdit && isBuy) _protectionCard(context),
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
          // Four portfolio names share the row on a phone, so the label is small and the padding
          // tight: at the default size "Momentum" wrapped onto two lines.
          style: const ButtonStyle(
            visualDensity: VisualDensity.compact,
            textStyle: WidgetStatePropertyAll(TextStyle(fontSize: 12)),
            padding: WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 6, vertical: 8)),
          ),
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
