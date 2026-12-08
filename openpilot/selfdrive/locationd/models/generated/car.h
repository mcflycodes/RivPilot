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
void car_err_fun(double *nom_x, double *delta_x, double *out_2567502588728212386);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_1414447909660130646);
void car_H_mod_fun(double *state, double *out_4745506281093982736);
void car_f_fun(double *state, double dt, double *out_2004814495902435089);
void car_F_fun(double *state, double dt, double *out_5341504292441563888);
void car_h_25(double *state, double *unused, double *out_4109275494112855511);
void car_H_25(double *state, double *unused, double *out_6149874061780415343);
void car_h_24(double *state, double *unused, double *out_8110513319034789232);
void car_H_24(double *state, double *unused, double *out_6620331543823754067);
void car_h_30(double *state, double *unused, double *out_3771997156641193674);
void car_H_30(double *state, double *unused, double *out_6279213008923655413);
void car_h_26(double *state, double *unused, double *out_1453910059194131273);
void car_H_26(double *state, double *unused, double *out_8555366693055080049);
void car_h_27(double *state, double *unused, double *out_9071655491794148743);
void car_H_27(double *state, double *unused, double *out_8453976320724080324);
void car_h_29(double *state, double *unused, double *out_735211105196860989);
void car_H_29(double *state, double *unused, double *out_5768981664609263229);
void car_h_28(double *state, double *unused, double *out_8089571398458850631);
void car_H_28(double *state, double *unused, double *out_7595363392030757813);
void car_h_31(double *state, double *unused, double *out_4387385187150884481);
void car_H_31(double *state, double *unused, double *out_6119228099903454915);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}