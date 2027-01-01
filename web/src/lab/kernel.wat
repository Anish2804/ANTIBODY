;; Dense products of linear.ts in two-lane float64 SIMD. They are nearly all of the training time.
;; Addresses are bytes. Matrices are stored by row; w and the outputs have k columns. Callers
;; keep k even by padding, so no scalar tail is needed.
(module
  (memory (import "env" "memory") 1)

  ;; out[0..k) += a0*w0[] + a1*w1[] + a2*w2[] + a3*w3[], the w rows being $stride bytes apart.
  (func $four (param $out i32) (param $w i32) (param $stride i32)
    (param $a0 f64) (param $a1 f64) (param $a2 f64) (param $a3 f64)
    (local $v0 v128) (local $v1 v128) (local $v2 v128) (local $v3 v128)
    (local $w1 i32) (local $w2 i32) (local $w3 i32) (local $end i32)
    (local.set $v0 (f64x2.splat (local.get $a0)))
    (local.set $v1 (f64x2.splat (local.get $a1)))
    (local.set $v2 (f64x2.splat (local.get $a2)))
    (local.set $v3 (f64x2.splat (local.get $a3)))
    (local.set $w1 (i32.add (local.get $w) (local.get $stride)))
    (local.set $w2 (i32.add (local.get $w1) (local.get $stride)))
    (local.set $w3 (i32.add (local.get $w2) (local.get $stride)))
    (local.set $end (i32.add (local.get $out) (local.get $stride)))
    (loop $next
      (v128.store (local.get $out)
        (f64x2.add (v128.load (local.get $out))
          (f64x2.add
            (f64x2.add (f64x2.mul (local.get $v0) (v128.load (local.get $w)))
                       (f64x2.mul (local.get $v1) (v128.load (local.get $w1))))
            (f64x2.add (f64x2.mul (local.get $v2) (v128.load (local.get $w2)))
                       (f64x2.mul (local.get $v3) (v128.load (local.get $w3)))))))
      (local.set $out (i32.add (local.get $out) (i32.const 16)))
      (local.set $w (i32.add (local.get $w) (i32.const 16)))
      (local.set $w1 (i32.add (local.get $w1) (i32.const 16)))
      (local.set $w2 (i32.add (local.get $w2) (i32.const 16)))
      (local.set $w3 (i32.add (local.get $w3) (i32.const 16)))
      (br_if $next (i32.lt_u (local.get $out) (local.get $end)))))

  ;; out = X * W. Both X dimensions are multiples of four, padded with zeros.
  (func (export "multiply") (param $x i32) (param $rows i32) (param $columns i32) (param $k i32) (param $w i32) (param $out i32)
    (local $stride i32) (local $r i32) (local $c i32) (local $wc i32)
    (local.set $stride (i32.shl (local.get $k) (i32.const 3)))
    (memory.fill (local.get $out) (i32.const 0) (i32.mul (local.get $rows) (local.get $stride)))
    (loop $row
      (local.set $c (i32.const 0))
      (local.set $wc (local.get $w))
      (loop $column
        (call $four (local.get $out) (local.get $wc) (local.get $stride)
          (f64.load (local.get $x)) (f64.load offset=8 (local.get $x))
          (f64.load offset=16 (local.get $x)) (f64.load offset=24 (local.get $x)))
        (local.set $x (i32.add (local.get $x) (i32.const 32)))
        (local.set $wc (i32.add (local.get $wc) (i32.shl (local.get $stride) (i32.const 2))))
        (local.set $c (i32.add (local.get $c) (i32.const 4)))
        (br_if $column (i32.lt_u (local.get $c) (local.get $columns))))
      (local.set $out (i32.add (local.get $out) (local.get $stride)))
      (local.set $r (i32.add (local.get $r) (i32.const 1)))
      (br_if $row (i32.lt_u (local.get $r) (local.get $rows)))))

  ;; out = X^T * R, four rows of X at a time.
  (func (export "multiplyTransposed") (param $x i32) (param $rows i32) (param $columns i32) (param $k i32) (param $r i32) (param $out i32)
    (local $stride i32) (local $width i32) (local $i i32) (local $c i32) (local $o i32)
    (local $x1 i32) (local $x2 i32) (local $x3 i32)
    (local.set $stride (i32.shl (local.get $k) (i32.const 3)))
    (local.set $width (i32.shl (local.get $columns) (i32.const 3)))
    (memory.fill (local.get $out) (i32.const 0) (i32.mul (local.get $columns) (local.get $stride)))
    (loop $row
      (local.set $x1 (i32.add (local.get $x) (local.get $width)))
      (local.set $x2 (i32.add (local.get $x1) (local.get $width)))
      (local.set $x3 (i32.add (local.get $x2) (local.get $width)))
      (local.set $c (i32.const 0))
      (local.set $o (local.get $out))
      (loop $column
        (call $four (local.get $o) (local.get $r) (local.get $stride)
          (f64.load (i32.add (local.get $x) (local.get $c))) (f64.load (i32.add (local.get $x1) (local.get $c)))
          (f64.load (i32.add (local.get $x2) (local.get $c))) (f64.load (i32.add (local.get $x3) (local.get $c))))
        (local.set $o (i32.add (local.get $o) (local.get $stride)))
        (local.set $c (i32.add (local.get $c) (i32.const 8)))
        (br_if $column (i32.lt_u (local.get $c) (local.get $width))))
      (local.set $x (i32.add (local.get $x3) (local.get $width)))
      (local.set $r (i32.add (local.get $r) (i32.shl (local.get $stride) (i32.const 2))))
      (local.set $i (i32.add (local.get $i) (i32.const 4)))
      (br_if $row (i32.lt_u (local.get $i) (local.get $rows))))))
