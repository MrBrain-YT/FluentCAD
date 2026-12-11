"""Non-geometric annotations carried with a document's parameter expressions."""

from copy import deepcopy


COMMENT_LIMIT = 512
_UNCHANGED = object()


class ParameterExpressions(dict):
    """An expression mapping with associated document comments and favorites.

    Rebuilds pass this mapping through unchanged; numeric evaluation and
    equality depend only on the ordinary mapping entries. The feature graph
    serializes annotations separately so older readers still see a plain
    mapping of names to valid expressions.
    """

    def __init__(self, expressions, annotations=_UNCHANGED):
        super().__init__(deepcopy(dict(expressions)))
        if annotations is _UNCHANGED:
            annotations = getattr(expressions, '_annotations', {})
            annotations = {key: values for key, values in annotations.items() if key in self}
        if not isinstance(annotations, dict) or set(annotations) - self.keys():
            raise ValueError('Invalid parameter annotations.')
        self._annotations = {}
        for name, info in annotations.items():
            if not isinstance(info, dict) or set(info) - {'comment', 'favorite'}:
                raise ValueError(f'Invalid annotations for parameter {name}.')
            comment, favorite = info.get('comment', ''), info.get('favorite', False)
            if not isinstance(comment, str) or len(comment) > COMMENT_LIMIT or '\x00' in comment:
                raise ValueError(f'Enter a comment of at most {COMMENT_LIMIT} characters for {name}.')
            if type(favorite) is not bool:
                raise ValueError(f'Invalid favorite flag for parameter {name}.')
            annotation = {}
            if comment:
                annotation['comment'] = comment
            if favorite:
                annotation['favorite'] = True
            if annotation:
                self._annotations[name] = annotation

    @property
    def annotations(self):
        return deepcopy(self._annotations)

    def with_expressions(self, expressions):
        # Callers supplying plain expression mappings (older dialogs) retain
        # annotations of unchanged names; a new annotated mapping is explicit.
        if isinstance(expressions, ParameterExpressions):
            return ParameterExpressions(expressions)
        return ParameterExpressions(expressions, {name: info for name, info in self._annotations.items()
                                                  if name in expressions})
