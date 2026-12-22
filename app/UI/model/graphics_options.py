"""Small graphics presets shared by Preferences and the viewport menu."""
from dataclasses import dataclass


GRAPHICS_PRESET_NAMES = ('Performance', 'Balanced', 'Quality', 'Automatic', 'Custom')
EFFECT_KEYS = ('edges', 'advanced_transparency')
SCENE_LIGHTING = ('Off', 'Object Shadows', 'Ambient Occlusion')


@dataclass(frozen=True)
class GraphicsOptions:
    preset: str = 'Balanced'
    antialias: bool = True
    transparency: bool = True
    peels: int = 8
    scene_lighting: str = 'Off'

    @classmethod
    def from_preferences(cls, values):
        preset = values.get('quality', 'Balanced')
        if preset == 'Performance':
            return cls(preset, False, False, 4)
        if preset=='Automatic':
            lighting=values.get('scene_lighting','Off')
            return cls(preset,bool(values.get('edges',True)),bool(values.get('advanced_transparency',True)),8,
                       lighting if lighting in SCENE_LIGHTING else 'Off')
        if preset not in GRAPHICS_PRESET_NAMES:
            preset = 'Balanced'
        lighting = values.get('scene_lighting', 'Off')
        return cls(preset, bool(values.get('edges', True)),
                   bool(values.get('advanced_transparency', True)), 24 if preset == 'Quality' else 8,
                   lighting if lighting in SCENE_LIGHTING else 'Off')

    def preferences(self):
        return {'quality': self.preset, 'edges': self.antialias, 'advanced_transparency': self.transparency,
                'scene_lighting': self.scene_lighting}

    def choose(self, preset):
        if preset not in GRAPHICS_PRESET_NAMES:
            raise ValueError('Unknown graphics preset.')
        if preset == 'Performance':
            return GraphicsOptions(preset, False, False, 4)
        if preset == 'Custom':
            return GraphicsOptions(preset, self.antialias, self.transparency, 8, self.scene_lighting)
        return GraphicsOptions(preset, True, True, 24 if preset == 'Quality' else 8)

    def change_effect(self, key, value):
        if key not in EFFECT_KEYS:
            raise ValueError('Unknown graphics effect.')
        return GraphicsOptions('Custom', bool(value) if key == 'edges' else self.antialias,
                               bool(value) if key == 'advanced_transparency' else self.transparency, 8,
                               self.scene_lighting)

    def change_lighting(self, lighting):
        if lighting not in SCENE_LIGHTING:
            raise ValueError('Unknown scene lighting effect.')
        return GraphicsOptions('Custom', self.antialias, self.transparency, 8, lighting)

    def apply(self, renderer):
        renderer.SetUseFXAA(self.antialias)
        renderer.SetUseDepthPeeling(self.transparency)
        renderer.SetMaximumNumberOfPeels(self.peels)
