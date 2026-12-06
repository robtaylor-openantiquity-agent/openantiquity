Visible opening line.

<!-- HIDDEN-COMMENT -->

<!-- HIDDEN-UNCLOSED-COMMENT-STARTS

still inside it

--> Visible after the comment.

![HIDDEN-ALT](https://example.org/a.png)

![a [b] HIDDEN-NESTED-ALT](https://example.org/b.png)

[link text](https://example.org/x "HIDDEN-TITLE-DQ") and [more](https://example.org/y (HIDDEN-TITLE-PAREN)) and [angle](<https://example.org/w> 'HIDDEN-TITLE-SQ').

[the map](https://example.org/DESTINATION-TEXT-IN-URL)

[used]: https://example.org/used "HIDDEN-REF-TITLE"
[unused]: https://example.org/HIDDEN-UNUSED-URL
[next]: https://example.org/next
  "HIDDEN-NEXT-LINE-TITLE"

See [used] and [next].

<details><summary>Summary shown</summary>

Folded text DETAILS-BODY.

</details>

<span hidden>ATTR-HIDDEN-TEXT</span>
<div style="display:none">STYLE-NONE-TEXT</div>
<span aria-label="HIDDEN-ARIA" title="HIDDEN-SPAN-TITLE" data-x="HIDDEN-DATA">span text</span>
<a href="https://example.org/z" title="HIDDEN-A-TITLE">anchor text</a>
<img alt="x > HIDDEN-ALT-AFTER-GT" src="https://example.org/c.png" title="HIDDEN-IMG-TITLE">
<sub>small SUB-TEXT</sub>
<picture><source srcset="https://example.org/HIDDEN-SRCSET.png"><img src="https://example.org/d.png"></picture>
<script>SCRIPT-TEXT</script>
<style>STYLE-ELEMENT-TEXT</style>
<noscript>NOSCRIPT-TEXT</noscript>
<template>TEMPLATE-TEXT</template>
<input type="hidden" value="HIDDEN-INPUT">
<font color="white">WHITE-FONT-TEXT</font>
<?xml HIDDEN-PROCESSING-INSTRUCTION ?>
<!DOCTYPE HIDDEN-DOCTYPE>
<![CDATA[ CDATA-TEXT ]]>

Entity: &#72;&#73; and &lt;b&gt; and &#64;someone-entity and &commat;other-entity.

Zero​width, tag󠁁chars, bidi‮override‬, fillerㅤhere, braille⠀blank, selector️here, line separator.

Mention @octocat and issue #1 and other/repo#2 and https://github.com/octocat/hello-world/issues/1.

$\phantom{HIDDEN-PHANTOM}\text{MATH-TEXT}$

```mermaid
graph TD
  A[Shown node] --> B
  %% HIDDEN-MERMAID-COMMENT
```

```python
@decorator  # code <!-- IN-CODE-COMMENT -->
```

Footnote here[^1].

[^1]: FOOTNOTE-TEXT
