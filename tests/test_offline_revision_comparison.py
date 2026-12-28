"""Three resident versions distinguish edits without merging or writing files."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.named_project_versions import list_named_versions, project_revision, save_named_version
from UI.model.offline_project_copy import OfflineWorkspace, review_offline_project, write_offline_project
from UI.model.portable_project import _read_local
from UI.model.offline_revision_comparison import compare_revision_graphs, review_offline_revision_comparison
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import save_snapshot
from test_offline_shared_revision import stock


class OfflineRevisionComparisonTest(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name).resolve()
        self.shared,self.local=(root/name for name in ('Shared','Offline'))
        self.shared.mkdir()
        self.local.mkdir()
        self.folder=SharedProjectFolder.from_path(self.shared)
        self.workspace=OfflineWorkspace.from_path(self.local,self.shared)
        self.head=self.shared/'Проект.fcad'
        self.a=stock('Основа')
        self.b=stock('Деталь',3,self.a.id)
        self.c=stock('Дополнение',4,self.a.id)
        self.d=stock('Другая деталь',5,self.a.id)
        self.steps=(self.a,self.b,self.c,self.d)
        self._save(self.head,self.steps)
        candidate=review_offline_project(self.head,self.folder,self.workspace.folder)
        self.working=write_offline_project(candidate,'Локальная копия.fcad')
        save_named_version(self.head,'До выезда',project_revision(self.head))
        self.base,=list_named_versions(self.head)

    def _graph(self,steps,params=None):
        return FeatureGraph(steps,parameters=params or {'m':3.,'n':4.})

    def _save(self,path,steps,params=None):
        graph=self._graph(steps,params)
        save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)

    def review(self,**kwargs):
        return review_offline_revision_comparison(self.workspace,self.working,self.folder,self.head,self.base,**kwargs)

    def test_comparison_is_read_only_and_classifies_identical_and_divergent_edits(self):
        d=replace(self.d,name='Идентичная правка')
        self._save(self.working,(self.a,replace(self.b,name='Локальная'),self.c,d),{'m':5.,'n':4.})
        self._save(self.head,(self.a,replace(self.b,name='Общая'),d),{'m':6.,'n':4.,'q':1.})
        files=(self.head,self.working,self.base.path)
        original={path:(path.read_bytes(),project_revision(path)) for path in files}
        review=self.review()
        result=review.require_current()
        records={row.identity:row for row in result.features}
        self.assertEqual((records[self.b.id].offline,records[self.b.id].shared),('changed','changed'))
        self.assertFalse(records[self.b.id].same_result)
        self.assertTrue(records[self.d.id].same_result)
        self.assertEqual(records[self.c.id].shared,'removed')
        self.assertEqual({r.identity for r in result.diverged},{self.b.id,'m'})
        self.assertEqual({path:(path.read_bytes(),project_revision(path)) for path in files},original)
        self.assertEqual(len(tuple(self.shared.glob('*.fcad'))),1)

    def test_dependency_warning_follows_transitive_ancestors_but_not_other_branches(self):
        child=stock('Child',7,self.b.id)
        grand=stock('Grandchild',8,child.id)
        base=self._graph((self.a,self.b,child,grand,self.c))
        offline=self._graph((self.a,self.b,child,replace(grand,name='Local'),replace(self.c,name='Independent')))
        shared=self._graph((self.a,replace(self.b,name='Upstream'),child,grand,self.c))
        comparison=compare_revision_graphs(base,offline,shared)
        self.assertEqual(comparison.offline_dependency_overlap,(grand.id,))
        self.assertFalse(comparison.shared_dependency_overlap)
        self.assertFalse(comparison.diverged)

    def test_resident_comparison_flags_shared_parameter_used_only_by_added_local_datum(self):
        datum=Feature.create('Локальная плоскость','datum_plane',{'origin':[0.,0.,'m']})
        self._save(self.working,(*self.steps,datum))
        self._save(self.head,self.steps,{'m':6.,'n':4.})
        files=(self.head,self.working,self.base.path)
        before={path:(path.read_bytes(),project_revision(path)) for path in files}
        result=self.review().require_current()
        self.assertEqual([(item.identity,item.parameters) for item in result.offline_numeric_influence],
                         [(datum.id,('m',))])
        self.assertFalse(result.shared_numeric_influence)
        self.assertEqual({path:(path.read_bytes(),project_revision(path)) for path in files},before)

    def test_order_only_conflict_is_not_misreported_as_record_edits(self):
        base=self._graph(self.steps)
        offline=self._graph((self.a,self.c,self.b,self.d))
        shared=self._graph((self.a,self.b,self.d,self.c))
        result=compare_revision_graphs(base,offline,shared)
        self.assertTrue(result.offline_reordered and result.shared_reordered and result.order_conflict)
        self.assertFalse(result.features)
        self.assertFalse(compare_revision_graphs(base,offline,offline).order_conflict)
        self.assertFalse(compare_revision_graphs(base,self._graph((self.a,self.c,self.d)),base).offline_reordered)

    def test_changed_inputs_and_canceled_review_are_not_current(self):
        proof=self.review()
        with self.assertRaisesRegex(ValueError,'workspace changed'):
            proof.require_current(lambda:False)
        self._save(self.working,(replace(self.a,name='New'),*self.steps[1:]))
        with self.assertRaises((ValueError,OSError)):
            proof.require_current()
        other=self.review()
        self._save(self.base.path,(replace(self.a,name='Base was replaced'),*self.steps[1:]))
        with self.assertRaises((ValueError,OSError)):
            other.require_current()
        with self.assertRaisesRegex(ValueError,'named starting version'):
            self.review()

    def test_a_version_from_another_project_is_not_a_valid_base(self):
        other=self.shared/'Other.fcad'
        self._save(other,self.steps)
        save_named_version(other,'Same label',project_revision(other))
        mismatch,=list_named_versions(other)
        with self.assertRaisesRegex(ValueError,'named starting version'):
            review_offline_revision_comparison(self.workspace,self.working,self.folder,self.head,mismatch)

    def test_read_race_does_not_return_a_review(self):
        def read(path,*args):
            data,stamp=_read_local(path,*args)
            if path==self.head:
                self._save(self.working,(replace(self.a,name='Late write'),*self.steps[1:]))
            return data,stamp
        with patch('UI.model.offline_revision_comparison._read_local',side_effect=read):
            with self.assertRaises((ValueError,OSError)):
                self.review()
