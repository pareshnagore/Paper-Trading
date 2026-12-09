import 'package:flutter/material.dart';

import 'api.dart';
import 'theme.dart';

const _activeSell = {'WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED'};

/// Sell ticket for one position: Limit, Market or Stop-loss, partial quantity, and Exit All Now.
/// Opened by Exit on a position card, or by Edit on an unfilled sell order (editOrder set).
///
/// Rules shown here are the backend's rules: quantity cannot exceed the free shares (position minus
/// every other active sell); a partly filled sell can only change its quantity; a fired stop-loss
/// cannot be edited; Exit All Now cancels every active sell and sells the whole position at market.
class ExitTicketPage extends StatefulWidget {
  const ExitTicketPage({
    super.key,
    required this.api,
    required this.tradeId,
    required this.symbol,
    this.editOrder,
  });

  final Api api;
  final String tradeId;
  final String symbol;
  final Map<String, dynamic>? editOrder;

  @override
  State<ExitTicketPage> createState() => _ExitTicketPageState();
}

class _ExitTicketPageState extends State<ExitTicketPage> {
  bool _loading = true;
  bool _busy = false;
  String? _error;

  int _openQty = 0;
  List<Map<String, dynamic>> _activeSells = [];

  String _type = 'LIMIT'; // LIMIT | MARKET | SL
  String _rule = 'INTRADAY_HARD'; // INTRADAY_HARD | CANDLE15_CLOSE | DAILY_CLOSE | TRAILING_GAP
  String _validity = 'GTC';
  final _qty = TextEditingController();
  final _price = TextEditingController();
  final _trigger = TextEditingController();
  final _gap = TextEditingController();

  bool get _editing => widget.editOrder != null;
  bool get _partlyFilled => _editing && (widget.editOrder!['filled_qty'] as int? ?? 0) > 0;
  bool get _trailing => _rule == 'TRAILING_GAP';

  int _remaining(Map<String, dynamic> o) =>
      (o['qty'] as int? ?? 0) - (o['filled_qty'] as int? ?? 0);

  Map<String, dynamic>? get _activeSl {
    for (final o in _activeSells) {
      if (o['sl_kind'] != null) return o;
    }
    return null;
  }

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _qty.dispose();
    _price.dispose();
    _trigger.dispose();
    _gap.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final trade = await widget.api.trade(widget.tradeId);
      _openQty = trade['open_qty'] as int? ?? 0;
      final orders = await widget.api.orders(tradeId: widget.tradeId);
      _activeSells = [
        for (final o in orders)
          if (o['side'] == 'SELL' && _activeSell.contains(o['status'])) o,
      ];
      if (_editing) {
        final o = widget.editOrder!;
        _type = o['sl_kind'] != null ? 'SL' : (o['order_type'] == 'MARKET' ? 'MARKET' : 'LIMIT');
        _rule = (o['sl_kind'] as String?) ?? 'INTRADAY_HARD';
        _validity = (o['validity'] as String?) ?? 'GTC';
        _qty.text = '${o['qty']}';
        _price.text = (o['limit_price'] as String?) ?? '';
        _trigger.text = (o['trigger_price'] as String?) ?? '';
        _gap.text = (o['trail_gap'] as String?) ?? '';
      } else {
        _qty.text = '$_maxQty';
      }
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Shares free for this ticket. Excludes the sell being edited (its own remaining is free to
  /// reassign) and, when a stop-loss is set and this is a new stop, the stop it would replace.
  int get _maxQty {
    final reserved = _activeSells.fold<int>(0, (s, o) => s + _remaining(o));
    var free = _openQty - reserved;
    if (_editing) free += _remaining(widget.editOrder!);
    final sl = _activeSl;
    if (_type == 'SL' && !_editing && sl != null) free += _remaining(sl);
    return free < 0 ? 0 : free;
  }

  int get _minQty => _partlyFilled ? (widget.editOrder!['filled_qty'] as int) : 1;

  String? _validate() {
    final q = int.tryParse(_qty.text.trim());
    if (q == null) return 'Enter a whole quantity.';
    if (q < _minQty) return _partlyFilled ? 'Already filled $_minQty: quantity cannot go below it.' : 'Quantity must be at least 1.';
    if (q > _maxQty) return 'Quantity $q is more than the free shares ($_maxQty).';
    if (_type == 'LIMIT') {
      final p = double.tryParse(_price.text.trim());
      if (p == null || p <= 0) return 'Enter a limit price above zero.';
    }
    if (_type == 'SL') {
      if (_trailing) {
        final g = double.tryParse(_gap.text.trim());
        if (g == null || g <= 0) return 'Enter a trailing gap above zero.';
      } else {
        final t = double.tryParse(_trigger.text.trim());
        if (t == null || t <= 0) return 'Enter a trigger price above zero.';
      }
    }
    return null;
  }

  Future<void> _submit() async {
    final problem = _validate();
    if (problem != null) {
      setState(() => _error = problem);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final qty = int.parse(_qty.text.trim());
    try {
      if (_editing) {
        await widget.api.editSell(
          orderId: widget.editOrder!['id'] as String,
          qty: qty,
          kind: _type,
          validity: _type == 'SL' ? 'GTC' : _validity,
          limitPrice: _type == 'LIMIT' ? _price.text.trim() : null,
          slKind: _type == 'SL' ? _rule : null,
          triggerPrice: _type == 'SL' && !_trailing ? _trigger.text.trim() : null,
          trailGap: _type == 'SL' && _trailing ? _gap.text.trim() : null,
        );
      } else if (_type == 'SL') {
        await widget.api.setStop(
          tradeId: widget.tradeId,
          kind: _rule,
          stopPrice: _trailing ? null : _trigger.text.trim(),
          trailGap: _trailing ? _gap.text.trim() : null,
          qty: qty,
        );
      } else {
        await widget.api.placeOrder(
          tradeId: widget.tradeId,
          side: 'SELL',
          orderType: _type,
          qty: qty,
          limitPrice: _type == 'LIMIT' ? _price.text.trim() : null,
          validity: _validity,
        );
      }
      if (mounted) Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.message;
        });
      }
    }
  }

  Future<void> _exitAllNow() async {
    final active = _activeSells.length;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Exit All Now: ${widget.symbol}?'),
        content: Text(
            'Cancels $active active sell ${active == 1 ? 'order' : 'orders'} on this position and sells '
            'all $_openQty shares at market against the current bid book. Any unfilled part is reported.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: Brand.sell),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Exit All Now'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final r = await widget.api.exitAll(widget.tradeId);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Exit All Now: ${r['status']}, ${r['filled_qty']} of ${r['requested_qty']} filled.')));
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.message;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final title = _editing ? 'Edit sell · ${widget.symbol}' : 'Sell · ${widget.symbol}';

    if (_loading) {
      return Scaffold(appBar: AppBar(title: Text(title)), body: const Center(child: CircularProgressIndicator()));
    }
    final free = _maxQty;
    final qtyValue = int.tryParse(_qty.text.trim()) ?? 0;
    final afterFree = free - qtyValue;
    final sl = _activeSl;

    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
        children: [
          Wrap(spacing: 8, runSpacing: 8, children: [
            TagChip(label: 'Position $_openQty', color: scheme.primary),
            TagChip(label: 'Free $free', color: Brand.buy),
            if (sl != null)
              TagChip(
                label: sl['trail_gap'] != null
                    ? 'Trail ${sl['trail_gap']} @ ${sl['trigger_price']}'
                    : 'Stop ${_ruleLabel(sl['sl_kind'] as String?)} @ ${sl['trigger_price']}',
                color: Brand.sell,
              ),
          ]),
          const SizedBox(height: 16),
          if (_partlyFilled)
            Container(
              padding: const EdgeInsets.all(12),
              margin: const EdgeInsets.only(bottom: 12),
              decoration: BoxDecoration(
                color: Brand.warn.withValues(alpha: 0.12),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(
                'Partly filled (${widget.editOrder!['filled_qty']}). Only the quantity can change.',
                style: tt.bodyMedium,
              ),
            ),
          Text('Order type', style: tt.labelLarge),
          const SizedBox(height: 6),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'LIMIT', label: Text('Limit')),
              ButtonSegment(value: 'MARKET', label: Text('Market')),
              ButtonSegment(value: 'SL', label: Text('Stop-loss')),
            ],
            selected: {_type},
            showSelectedIcon: false,
            onSelectionChanged: _partlyFilled ? null : (s) => setState(() => _type = s.first),
          ),
          const SizedBox(height: 16),
          Text('Quantity', style: tt.labelLarge),
          const SizedBox(height: 6),
          TextField(
            controller: _qty,
            keyboardType: TextInputType.number,
            decoration: InputDecoration(
              hintText: 'Up to $free',
              helperText: 'Free shares: $free',
              suffixIcon: TextButton(
                onPressed: () => setState(() => _qty.text = '$free'),
                child: const Text('All free'),
              ),
            ),
            onChanged: (_) => setState(() {}),
          ),
          const SizedBox(height: 16),
          if (_type == 'LIMIT') ...[
            Text('Limit price (₹)', style: tt.labelLarge),
            const SizedBox(height: 6),
            TextField(
              controller: _price,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(hintText: 'Sell at this price or better'),
            ),
          ],
          if (_type == 'MARKET')
            Text(
              'Sells now at market against the current bid book. Nothing is priced from LTP. '
              'If the book cannot cover it, the unfilled part is reported.',
              style: tt.bodyMedium,
            ),
          if (_type == 'SL') ...[
            Text('Stop rule', style: tt.labelLarge),
            const SizedBox(height: 6),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'INTRADAY_HARD', label: Text('Instant')),
                ButtonSegment(value: 'CANDLE15_CLOSE', label: Text('15-min')),
                ButtonSegment(value: 'DAILY_CLOSE', label: Text('EOD')),
                ButtonSegment(value: 'TRAILING_GAP', label: Text('Trail')),
              ],
              selected: {_rule},
              showSelectedIcon: false,
              onSelectionChanged: (s) => setState(() => _rule = s.first),
            ),
            const SizedBox(height: 8),
            Text(_ruleHelp(_rule), style: tt.bodySmall),
            const SizedBox(height: 12),
            if (_trailing) ...[
              Text('Trail gap (₹ per share)', style: tt.labelLarge),
              const SizedBox(height: 6),
              TextField(
                controller: _gap,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(
                    hintText: 'The stop follows the high, this far behind'),
              ),
              if (_editing && widget.editOrder!['trigger_price'] != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    'Live stop ${widget.editOrder!['trigger_price']} at a high of '
                    '${widget.editOrder!['hwm_price'] ?? '—'}. A new gap moves that same stop.',
                    style: tt.bodySmall,
                  ),
                ),
            ] else ...[
              Text('Trigger price (₹)', style: tt.labelLarge),
              const SizedBox(height: 6),
              TextField(
                controller: _trigger,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(hintText: 'Sell if the price falls to this'),
              ),
            ],
            if (sl != null && _type == 'SL' && !_editing)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  'Replaces the current stop-loss (${_ruleLabel(sl['sl_kind'] as String?)} @ '
                  '${sl['trigger_price']}). The old one is cancelled.',
                  style: tt.bodySmall?.copyWith(color: Brand.warn),
                ),
              ),
          ],
          if (_type != 'SL') ...[
            const SizedBox(height: 16),
            Text('Validity', style: tt.labelLarge),
            const SizedBox(height: 6),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'GTC', label: Text('GTC')),
                ButtonSegment(value: 'DAY', label: Text('Day')),
              ],
              selected: {_validity},
              showSelectedIcon: false,
              onSelectionChanged: (s) => setState(() => _validity = s.first),
            ),
          ],
          const SizedBox(height: 16),
          Text(
            qtyValue > 0
                ? 'Sell $qtyValue. Free after this: ${afterFree < 0 ? 0 : afterFree}.'
                : 'Enter a quantity.',
            style: tt.bodyMedium,
          ),
          if (_error != null) ...[
            const SizedBox(height: 12),
            Text(_error!, style: TextStyle(color: scheme.error)),
          ],
          const SizedBox(height: 20),
          FilledButton(
            onPressed: _busy ? null : _submit,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Text(_editing ? 'Save changes' : 'Place sell'),
            ),
          ),
          if (!_editing && _openQty > 0) ...[
            const SizedBox(height: 12),
            OutlinedButton.icon(
              onPressed: _busy ? null : _exitAllNow,
              style: OutlinedButton.styleFrom(foregroundColor: Brand.sell),
              icon: const Icon(Icons.warning_amber_rounded),
              label: const Padding(
                padding: EdgeInsets.symmetric(vertical: 4),
                child: Text('Exit All Now'),
              ),
            ),
          ],
        ],
      ),
    );
  }

  static String _ruleLabel(String? rule) => switch (rule) {
        'INTRADAY_HARD' => 'Instant',
        'CANDLE15_CLOSE' => '15-min close',
        'DAILY_CLOSE' => 'EOD close',
        'TRAILING_GAP' => 'Trailing',
        _ => '—',
      };

  static String _ruleHelp(String rule) => switch (rule) {
        'INTRADAY_HARD' => 'Sells when the price trades at or below the trigger.',
        'CANDLE15_CLOSE' => 'Sells when a completed 15-minute candle closes at or below the trigger.',
        'DAILY_CLOSE' =>
          'Checked on the official close. If the close is at or below the trigger, the next open places a '
              'limit 1% below the trigger, which becomes market after 15 minutes if unfilled.',
        'TRAILING_GAP' =>
          'The stop sits the gap below the highest price seen and follows it up, never down. Sells when '
              'the price trades at or below that stop. The high carries to the next session.',
        _ => '',
      };
}
