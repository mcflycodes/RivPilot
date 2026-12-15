#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_197531115231636491);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_4726598689336664548);
void car_H_mod_fun(double *state, double *out_8493532080001002708);
void car_f_fun(double *state, double dt, double *out_6631026075825776248);
void car_F_fun(double *state, double dt, double *out_1298071288564090354);
void car_h_25(double *state, double *unused, double *out_1867846781478699106);
void car_H_25(double *state, double *unused, double *out_2140734942991484834);
void car_h_24(double *state, double *unused, double *out_8564082157976091898);
void car_H_24(double *state, double *unused, double *out_1412625831209187895);
void car_h_30(double *state, double *unused, double *out_5505296309732721456);
void car_H_30(double *state, double *unused, double *out_4659067901498733461);
void car_h_26(double *state, double *unused, double *out_7599580528090799597);
void car_H_26(double *state, double *unused, double *out_1600768375882571390);
void car_h_27(double *state, double *unused, double *out_1168939269965633579);
void car_H_27(double *state, double *unused, double *out_2484304589698308550);
void car_h_29(double *state, double *unused, double *out_7939774496315984515);
void car_H_29(double *state, double *unused, double *out_5169299245813125645);
void car_h_28(double *state, double *unused, double *out_3832733997695212066);
void car_H_28(double *state, double *unused, double *out_86900228743595071);
void car_h_31(double *state, double *unused, double *out_4719981144997596057);
void car_H_31(double *state, double *unused, double *out_2226976478115922866);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}